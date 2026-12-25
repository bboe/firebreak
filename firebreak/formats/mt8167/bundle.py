from __future__ import annotations

import gzip
import hashlib
import pathlib
import struct

from firebreak.ui import FatalError

BOARD_IDENTITY = {
    "crumpet": (b"amzn,crumpet-pvt\0", b"Amazon Crumpet DVT\0"),
    "doebrite": (b"amzn,doebrite-pvt\0", b"Amazon Doebrite Dvt\0"),
}
COMMAND_LINE_SIZE = 512
CPIO_HEADER_SIZE = 110
DUMMY_ADDR = 0x44000000
FDT_BEGIN_NODE = 1
FDT_END = 9
FDT_END_NODE = 2
FDT_MAGIC = b"\xd0\x0d\xfe\xed"
FDT_NOP = 4
FDT_OFF = 0x980000
FDT_PROP = 3
KERNEL_ADDR = 0x40008000
KERNEL_OFF = 0xA00
MAX_DOWNLOAD = 0x8000000
MAX_KERNEL = 0x971000 - 0xA00 - 0x800
MAX_PROP_LEN = 0x2000
MEMORY_MAPS = (
    struct.pack(">QQ", 0x40000000, 0x20000000),
    struct.pack(">QQ", 0x40000000, 0x0F9C0000),
    struct.pack(">QQ", 0x40000000, 0x0F7C0000),
)
MEMORY_PATCHED = struct.pack(">QQ", 0x40000000, 0x0F7C0000)
MEMORY_REG_SIZE = 16
MIN_KERNEL = 0x100000
OS_VERSION = 0x0E0411A3
PAGE = 0x800
RAMDISK_ADDR = 0x45990000
RAMDISK_OFF = 0x990000
SECOND_ADDR = 0x40F00000
STAGE_ENTRY_THUMB = 0x45971001
STAGE_OFF = 0x971000
STAGE_SHA256 = "8f4fdc3833f40fa327b815506ae0d9c440df917bec1dda9ab8a0afe3ddd04b4c"

STAGE_SIZE = 0x1000
TAG_ADDR = 0x4E000000
ZIMAGE_MAGIC = bytes.fromhex("18286f01")


def android_id(*, image: bytes) -> bytes:
    kernel_size, ramdisk_size, second_size, page, dtb_size = (
        struct.unpack_from("<I", image, offset)[0] for offset in (8, 16, 24, 36, 40)
    )
    offsets = (page, page + rounded(page=page, size=kernel_size))
    offsets += (offsets[-1] + rounded(page=page, size=ramdisk_size),)
    offsets += (offsets[-1] + rounded(page=page, size=second_size),)
    digest = hashlib.sha1(usedforsecurity=False)
    for offset, size in zip(
        offsets, (kernel_size, ramdisk_size, second_size, dtb_size), strict=False
    ):
        digest.update(image[offset : offset + size])
        digest.update(struct.pack("<I", size))
    return digest.digest()


def appended_dtbs(*, kernel: bytes) -> list[tuple[int, bytes]]:
    result = []
    offset = 0
    while True:
        offset = kernel.find(FDT_MAGIC, offset)
        if offset < 0:
            break
        size = be32(data=kernel, offset=offset + 4)
        if not 0 < size <= len(kernel) - offset:
            raise FatalError(message=f"invalid appended FDT at {offset:#x}")
        result.append((offset, kernel[offset : offset + size]))
        offset += size
    if not result:
        raise FatalError(message="no FDTs in the recovery kernel")
    return result


def be32(*, data: bytes, offset: int) -> int:
    return struct.unpack_from(">I", data, offset)[0]


def begin_node(
    *, data: bytes, nodes: dict[str, dict[str, bytes]], offset: int, path: list[str]
) -> int:
    end = data.index(b"\0", offset)
    name = data[offset:end].decode("utf-8")
    if name:
        path.append(name)
    nodes["/" + "/".join(path)] = {}
    return (end + 4) & ~3


def boot_cmdline(*, ramdisk_size: int, readonly: bool, slot: str) -> bytes:
    extra = " echo.readonly=1" if readonly else ""
    return (
        "console=ttyMT0,921600n1 earlycon=uart8250,mmio32,0x11005000 "
        f"initrd={RAMDISK_ADDR:#x},{ramdisk_size:#x} "
        "androidboot.hardware=mt8167 androidboot.selinux=permissive "
        f"androidboot.slot_suffix=_{slot} androidboot.mode=recovery "
        "initcall_blacklist=mtk_wdt_driver_init "
        "initcall_blacklist=virtual_sensor_thermal_init "
        "initcall_blacklist=mt8167_cpufreq_driver_init "
        f"initcall_blacklist=mtk_cpufreq_init loglevel=8 root=/dev/ram"
        f" rdinit=/init{extra}"
    ).encode("ascii") + b"\0"


def build(
    *, fdt: bytes, kernel: bytes, ramdisk: bytes, readonly: bool, slot: str
) -> bytes:
    kernel_actual = len(kernel)
    kernel_size = kernel_actual + 0x200
    dummy_off = rounded(page=PAGE, size=PAGE + kernel_size)
    if not MIN_KERNEL <= kernel_actual <= MAX_KERNEL:
        raise FatalError(message="recovery kernel size out of bounds")
    if kernel[0x24:0x28] != ZIMAGE_MAGIC:
        raise FatalError(message="not an ARM zImage")
    if fdt[:4] != FDT_MAGIC or be32(data=fdt, offset=4) != len(fdt):
        raise FatalError(message="invalid recovery FDT")
    if ramdisk[:3] != b"\x1f\x8b\x08":
        raise FatalError(message="invalid recovery ramdisk")
    dummy = minimal_ramdisk()
    if dummy_off + len(dummy) > STAGE_OFF:
        raise FatalError(message="kernel and dummy ramdisk overlap the stage area")
    if RAMDISK_OFF + len(ramdisk) > MAX_DOWNLOAD:
        raise FatalError(message="bundle exceeds the LK download limit")
    cmdline = boot_cmdline(ramdisk_size=len(ramdisk), readonly=readonly, slot=slot)
    if len(cmdline) > COMMAND_LINE_SIZE:
        raise FatalError(message="boot command line too long")
    fdt = patch_bootargs(cmdline=cmdline, fdt=fdt)
    size = (
        max(FDT_OFF + len(fdt), dummy_off + len(dummy), RAMDISK_OFF + len(ramdisk))
        + 0xFFF
    ) & ~0xFFF
    out = bytearray(size)
    out[:8] = b"ANDROID!"
    struct.pack_into("<I", out, 8, kernel_size)
    struct.pack_into("<I", out, 12, KERNEL_ADDR)
    struct.pack_into("<I", out, 16, len(dummy))
    struct.pack_into("<I", out, 20, DUMMY_ADDR)
    struct.pack_into("<I", out, 28, SECOND_ADDR)
    struct.pack_into("<I", out, 32, TAG_ADDR)
    struct.pack_into("<I", out, 36, PAGE)
    struct.pack_into("<I", out, 44, OS_VERSION)
    out[48:64] = b"crumpet-recovery".ljust(16, b"\0")
    out[64 : 64 + len(cmdline)] = cmdline
    out[PAGE : PAGE + 0x200] = mtk_header(kernel=kernel)
    out[KERNEL_OFF : KERNEL_OFF + kernel_actual] = kernel
    out[dummy_off : dummy_off + len(dummy)] = dummy
    out[FDT_OFF : FDT_OFF + len(fdt)] = fdt
    out[RAMDISK_OFF : RAMDISK_OFF + len(ramdisk)] = ramdisk
    stage = lk_loader_stage()
    out[STAGE_OFF : STAGE_OFF + len(stage)] = stage
    out[576:608] = android_id(image=out) + bytes(12)
    return bytes(out)


def fdt_properties(*, data: bytes) -> dict[str, dict[str, bytes]]:
    if data[:4] != FDT_MAGIC or be32(data=data, offset=4) != len(data):
        raise FatalError(message="invalid FDT size")
    offset, path, nodes = be32(data=data, offset=8), [], {}
    strings = be32(data=data, offset=12)
    while True:
        if offset + 4 > len(data):
            raise FatalError(message="truncated FDT")
        token = be32(data=data, offset=offset)
        offset += 4
        if token == FDT_BEGIN_NODE:
            offset = begin_node(data=data, nodes=nodes, offset=offset, path=path)
        elif token == FDT_END_NODE:
            if path:
                path.pop()
        elif token == FDT_PROP:
            offset = read_property(
                data=data, nodes=nodes, offset=offset, path=path, strings=strings
            )
        elif token == FDT_NOP:
            pass
        elif token == FDT_END:
            return nodes
        else:
            raise FatalError(message=f"unknown FDT token {token:#x}")


def lk_loader_stage() -> bytes:
    data = (pathlib.Path(__file__).parent / "lk-loader-stage.bin").read_bytes()
    if len(data) != STAGE_SIZE or hashlib.sha256(data).hexdigest() != STAGE_SHA256:
        raise FatalError(message="the vendored MT8167 LK loader stage is corrupt")
    return data


def minimal_ramdisk() -> bytes:
    archive = newc_record(data=b"ro.secure=1\n", mode=0o100644, name="default.prop")
    archive += newc_record(
        data=b"#!/sbin/sh\n# Not used by the Fastboot handoff.\n",
        mode=0o100755,
        name="init",
    )
    archive += newc_record(data=b"", mode=0, name="TRAILER!!!")
    return gzip.compress(archive, compresslevel=9, mtime=0)


def mtk_header(*, kernel: bytes) -> bytes:
    if not MIN_KERNEL <= len(kernel) <= MAX_KERNEL:
        raise FatalError(message="recovery kernel size out of bounds")
    header = bytearray(0x200)
    struct.pack_into("<II", header, 0, 0x58881688, len(kernel))
    header[8:14] = b"KERNEL\0"
    header[0x20:] = b"\xff" * (0x200 - 0x20)
    return bytes(header)


def newc_record(*, data: bytes, mode: int, name: str) -> bytes:
    encoded = name.encode("utf-8") + b"\0"
    fields = [
        "00000000",
        f"{mode:08x}",
        "00000000",
        "00000000",
        "00000001",
        "00000000",
        f"{len(data):08x}",
        "00000000",
        "00000000",
        "00000000",
        "00000000",
        f"{len(encoded):08x}",
        "00000000",
    ]
    header = b"070701" + "".join(fields).encode("ascii")
    if len(header) != CPIO_HEADER_SIZE:
        raise FatalError(message="invalid newc header")
    pad = bytes((-(CPIO_HEADER_SIZE + len(encoded))) % 4)
    return header + encoded + pad + data + bytes((-len(data)) % 4)


def patch_bootargs(*, cmdline: bytes, fdt: bytes) -> bytes:
    nodes = fdt_properties(data=fdt)
    if "bootargs" not in nodes.get("/chosen", {}):
        raise FatalError(message="no /chosen/bootargs")
    strings, strings_size = be32(data=fdt, offset=12), be32(data=fdt, offset=32)
    found = None
    for offset in range(0, len(fdt) - 12, 4):
        if be32(data=fdt, offset=offset) != FDT_PROP:
            continue
        length = be32(data=fdt, offset=offset + 4)
        nameoff = be32(data=fdt, offset=offset + 8)
        if not (0 < length <= MAX_PROP_LEN and nameoff < strings_size):
            continue
        end = fdt.find(b"\0", strings + nameoff)
        if (
            end >= 0
            and fdt[strings + nameoff : end] == b"bootargs"
            and fdt[offset + 12 : offset + 12 + length] == nodes["/chosen"]["bootargs"]
        ):
            found = offset
            break
    if found is None:
        raise FatalError(message="cannot locate /chosen/bootargs")
    padded = (len(cmdline) + 3) & ~3
    old_padded = (be32(data=fdt, offset=found + 4) + 3) & ~3
    out = bytearray(fdt[: found + 4])
    out += struct.pack(">II", len(cmdline), be32(data=fdt, offset=found + 8))
    out += cmdline + bytes(padded - len(cmdline))
    out += fdt[found + 12 + old_padded :]
    shift = padded - old_padded
    struct.pack_into(">I", out, 4, len(out))
    struct.pack_into(">I", out, 12, be32(data=fdt, offset=12) + shift)
    struct.pack_into(">I", out, 36, be32(data=fdt, offset=36) + shift)
    out = bytes(out)
    if fdt_properties(data=out)["/chosen"]["bootargs"] != cmdline:
        raise FatalError(message="bootargs verification failed")
    return out


def patch_memory_249m(*, fdt: bytes) -> bytes:
    nodes = fdt_properties(data=fdt)
    path = "/memory@00000000" if "/memory@00000000" in nodes else "/memory"
    if path not in nodes or len(nodes[path].get("reg", b"")) != MEMORY_REG_SIZE:
        raise FatalError(message="missing /memory reg")
    before = nodes[path]["reg"]
    if before not in MEMORY_MAPS:
        raise FatalError(message=f"unexpected physical memory map: {before.hex()}")
    out = bytearray(fdt)
    start = out.find(before)
    if start < 0 or out[start : start + MEMORY_REG_SIZE] != before:
        raise FatalError(message="cannot locate /memory reg")
    out[start : start + MEMORY_REG_SIZE] = MEMORY_PATCHED
    return bytes(out)


def read_property(
    *,
    data: bytes,
    nodes: dict[str, dict[str, bytes]],
    offset: int,
    path: list[str],
    strings: int,
) -> int:
    length, nameoff = be32(data=data, offset=offset), be32(data=data, offset=offset + 4)
    offset += 8
    end = data.index(b"\0", strings + nameoff)
    key = data[strings + nameoff : end].decode("utf-8")
    node = "/" + "/".join(path)
    if node not in nodes or offset + length > len(data):
        raise FatalError(message="invalid FDT property")
    nodes[node][key] = data[offset : offset + length]
    return (offset + length + 3) & ~3


def recovery_bundle(
    *, board: str, kernel: bytes, ramdisk: bytes, readonly: bool, slot: str
) -> bytes:
    _, fdt = recovery_dtb(board=board, kernel=kernel)
    return build(
        fdt=patch_memory_249m(fdt=fdt),
        kernel=kernel,
        ramdisk=ramdisk,
        readonly=readonly,
        slot=slot,
    )


def recovery_dtb(*, board: str, kernel: bytes) -> tuple[int, bytes]:
    if board not in BOARD_IDENTITY:
        raise FatalError(message=f"unsupported board: {board!r}")
    want_compatible, want_model = BOARD_IDENTITY[board]
    candidates = []
    for offset, fdt in appended_dtbs(kernel=kernel):
        root = fdt_properties(data=fdt).get("/", {})
        if want_compatible in root.get("compatible", b""):
            if root.get("model") != want_model:
                raise FatalError(
                    message=f"unexpected {board} PVT model: {root.get('model')!r}"
                )
            candidates.append((offset, fdt))
    if len(candidates) != 1:
        raise FatalError(
            message=f"expected exactly one {board} PVT FDT in the recovery zImage"
        )
    return candidates[0]


def rounded(*, page: int, size: int) -> int:
    return (size + page - 1) // page * page
