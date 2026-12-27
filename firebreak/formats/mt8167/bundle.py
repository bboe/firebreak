from __future__ import annotations

import gzip
import hashlib
import pathlib
import struct

from firebreak.ui import FatalError

ATAG_PLACEHOLDER = b"\xa7" * 1024
BOARD_IDENTITY = {
    "crumpet": (b"amzn,crumpet-pvt\0", b"Amazon Crumpet DVT\0"),
    "doebrite": (b"amzn,doebrite-pvt\0", b"Amazon Doebrite Dvt\0"),
}
CAPTURE_FDT_CAP = 0xF000
CAPTURE_PREFIX = 8 + 404 + 4
CAPTURE_SIZE = CAPTURE_PREFIX + CAPTURE_FDT_CAP
CAPTURE_STAGE_SHA256 = (
    "fbe1e06fb35b5e11b4746d91bbd8b40847c7e4f5a8e41e3f51006f2d2dfee571"
)
COMMAND_LINE_SIZE = 512
CPIO_HEADER_SIZE = 110
DEST_MOVT_OFF = 0xC08
DEST_MOVW_OFF = 0xC04
DEVINFO_MOVT_OFF = 0xC10
DEVINFO_MOVW_OFF = 0xC0C
DEVINFO_PLACEHOLDER = b"\xa6" * 404
DUMMY_ADDR = 0x44000000
FDT_ADDR = 0x45980000
FDT_BEGIN_NODE = 1
FDT_END = 9
FDT_END_NODE = 2
FDT_MAGIC = b"\xd0\x0d\xfe\xed"
FDT_NOP = 4
FDT_OFF = 0x980000
FDT_PROP = 3
KERNEL_ADDR = 0x40008000
KERNEL_OFF = 0xA00
LK_DATA_PROPERTY = "echomuse,lk-device-data"
LK_PRELOADER_PROPERTY = "echomuse,preloader-atags"
MARKER_ARGS = 0xAA550300
MAX_CAPTURE_FDT = 0x20000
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
POOL_ARGS_A_OFF = 0xD48
POOL_ARGS_B_OFF = 0xD50
POOL_ARGS_END_OFF = 0xD54
RAMDISK_ADDR = 0x45990000
RAMDISK_CAPTURE_ADDR = 0x459A0000
RAMDISK_CAPTURE_OFF = 0x9A0000
RAMDISK_OFF = 0x990000
SECOND_ADDR = 0x40F00000
STAGE_ENTRY_THUMB = 0x45971001
STAGE_OFF = 0x971000
STAGE_SIZE = 0x1000
TAG_ADDR = 0x4E000000
ZIMAGE_MAGIC = bytes.fromhex("18286f01")


def _encode_movt(*, imm16: int, rd: int) -> bytes:
    i = (imm16 >> 11) & 1
    imm4 = (imm16 >> 12) & 0xF
    imm3 = (imm16 >> 8) & 0x7
    imm8 = imm16 & 0xFF
    return struct.pack(
        "<HH", 0xF2C0 | (i << 10) | imm4, (imm3 << 12) | (rd << 8) | imm8
    )


def _encode_movw(*, imm16: int, rd: int) -> bytes:
    i = (imm16 >> 11) & 1
    imm4 = (imm16 >> 12) & 0xF
    imm3 = (imm16 >> 8) & 0x7
    imm8 = imm16 & 0xFF
    return struct.pack(
        "<HH", 0xF240 | (i << 10) | imm4, (imm3 << 12) | (rd << 8) | imm8
    )


def _patch_movw_movt(*, addr: int, movw_off: int, stage: bytearray) -> None:
    hw2 = struct.unpack_from("<H", stage, movw_off + 2)[0]
    rd = (hw2 >> 8) & 0xF
    stage[movw_off : movw_off + 4] = _encode_movw(imm16=addr & 0xFFFF, rd=rd)
    stage[movw_off + 4 : movw_off + 8] = _encode_movt(
        imm16=(addr >> 16) & 0xFFFF, rd=rd
    )


def _serialize_fdt(*, nodes: dict[str, dict[str, bytes]], template: bytes) -> bytes:
    names: bytearray = bytearray()
    body: bytearray = bytearray()
    offsets: dict[str, int] = {}

    def emit(path: str) -> None:
        label = b"" if path == "/" else path.rsplit(maxsplit=1, sep="/")[1].encode()
        body.extend(
            struct.pack(">I", FDT_BEGIN_NODE)
            + (label + b"\0").ljust((len(label) + 4) & ~3)
        )
        for key, value in nodes[path].items():
            if key not in offsets:
                offsets[key] = len(names)
                names.extend(key.encode("ascii") + b"\0")
            body.extend(struct.pack(">III", FDT_PROP, len(value), offsets[key]))
            body.extend(value + bytes((-len(value)) % 4))
        for child in nodes:
            if child != "/" and (child.rsplit(maxsplit=1, sep="/")[0] or "/") == path:
                emit(child)
        body.extend(struct.pack(">I", FDT_END_NODE))

    emit("/")
    body.extend(struct.pack(">I", FDT_END))
    header = bytearray(template[: be32(data=template, offset=8)])
    struct.pack_into(">I", header, 4, len(header) + len(body) + len(names))
    struct.pack_into(">I", header, 12, len(header) + len(body))
    struct.pack_into(">II", header, 32, len(names), len(body))
    result = bytes(header + body + names)
    if fdt_properties(data=result) != nodes:
        raise FatalError(message="FDT serialization changed properties")
    return result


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
    if RAMDISK_CAPTURE_OFF + len(ramdisk) > MAX_DOWNLOAD:
        raise FatalError(message="bundle exceeds the LK download limit")
    capture_fdt, cmdline, stage = capture_payload(
        fdt=fdt, ramdisk_size=len(ramdisk), readonly=readonly, slot=slot
    )
    size = (
        max(
            FDT_OFF + len(capture_fdt),
            dummy_off + len(dummy),
            RAMDISK_CAPTURE_OFF + len(ramdisk),
        )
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
    out[FDT_OFF : FDT_OFF + len(capture_fdt)] = capture_fdt
    out[RAMDISK_CAPTURE_OFF : RAMDISK_CAPTURE_OFF + len(ramdisk)] = ramdisk
    out[STAGE_OFF : STAGE_OFF + len(stage)] = stage
    out[576:608] = android_id(image=out) + bytes(12)
    return bytes(out)


def capture_payload(
    *, fdt: bytes, ramdisk_size: int, readonly: bool, slot: str
) -> tuple[bytes, bytes, bytes]:
    cmdline = boot_cmdline(ramdisk_size=ramdisk_size, readonly=readonly, slot=slot)
    cmdline = cmdline.replace(
        f"{RAMDISK_ADDR:#x}".encode(), f"{RAMDISK_CAPTURE_ADDR:#x}".encode()
    )
    if len(cmdline) > COMMAND_LINE_SIZE:
        raise FatalError(message="boot command line too long")
    nodes = fdt_properties(data=fdt)
    nodes["/chosen"][LK_DATA_PROPERTY] = b"\xa5" * CAPTURE_SIZE
    nodes["/chosen"][LK_PRELOADER_PROPERTY] = ATAG_PLACEHOLDER
    nodes["/chosen"]["atag,devinfo"] = DEVINFO_PLACEHOLDER
    nodes["/chosen"]["bootargs"] = cmdline
    capture_fdt = _serialize_fdt(nodes=nodes, template=fdt)
    if len(capture_fdt) > MAX_CAPTURE_FDT:
        raise FatalError(message="capture FDT exceeds the reserved area")
    capture_dest = FDT_ADDR + capture_fdt.index(b"\xa5" * CAPTURE_SIZE)
    devinfo_dest = FDT_ADDR + capture_fdt.index(DEVINFO_PLACEHOLDER)
    args_dest = FDT_ADDR + capture_fdt.index(ATAG_PLACEHOLDER)
    stage = lk_capture_stage(
        args_addr=args_dest, capture_addr=capture_dest, devinfo_addr=devinfo_dest
    )
    return capture_fdt, cmdline, stage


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


def lk_capture_stage(*, args_addr: int, capture_addr: int, devinfo_addr: int) -> bytes:
    path = pathlib.Path(__file__).parent / "lk-capture-stage.bin"
    data = bytearray(path.read_bytes())
    if len(data) != STAGE_SIZE:
        raise FatalError(message="the vendored MT8167 capture stage has the wrong size")
    if hashlib.sha256(bytes(data)).hexdigest() != CAPTURE_STAGE_SHA256:
        raise FatalError(message="the vendored MT8167 capture stage is corrupt")
    _patch_movw_movt(addr=capture_addr, movw_off=DEST_MOVW_OFF, stage=data)
    _patch_movw_movt(addr=devinfo_addr, movw_off=DEVINFO_MOVW_OFF, stage=data)
    args_masked = args_addr & ~31
    struct.pack_into("<I", data, POOL_ARGS_A_OFF, args_addr)
    struct.pack_into("<I", data, POOL_ARGS_B_OFF, args_masked)
    struct.pack_into("<I", data, POOL_ARGS_END_OFF, args_addr + 1024)
    return bytes(data)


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
    start = strings + nameoff
    size_strings = be32(data=data, offset=32)
    limit = strings + size_strings
    end = data.find(b"\0", start, limit)
    if end < 0:
        end = data.find(b"\xff", start, limit)
        if end < 0:
            end = limit
    key = data[start:end].decode("latin-1")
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
