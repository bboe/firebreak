from __future__ import annotations

import hashlib
import struct
from typing import NamedTuple

from firebreak.formats.mt8167.bundle import (
    FDT_MAGIC,
    appended_dtbs,
    patch_bootargs,
)
from firebreak.ui import FatalError

AUTH_ENTRY_VA = 0x41E00F58
BOOT_SLOT_SIZE = 0xF40000
CONTAINER_MAGIC = b"ANDROID!"
COPY_BASE = 0x45000000
G1_SLOT = 0x41E38F00
G2_SLOT = 0x41E38E28
G3_SLOT = 0x41E38E24
HOOK_OFFSET = 0x942C0
KERNEL_ADDR = 0x40008000
KERNEL_LIMIT = 0x1000000
KERNEL_SIZE_FIELD = 0xF68DA9B1
LK_BODY_SHA256 = "0a78a3b4cdf525bdd7cf9b3cd0bb73a9a594d32ce89e8938702969c43e04142c"
LK_DSIZE = 233532
LK_IMAGE_OFFSET = 0x93368
LK_MAGIC = 0x58881688
LK_REGION_OFFSET = 0x200
LK_REGION_SIZE = 0x1080
MASK32 = 0xFFFFFFFF
NAME_OFFSET = 0x1800
NAND_READ_VA = 0x41E19B8C
OS_VERSION = 0x0E0411A3
PAGE_SIZE_FIELD = 0x03293368
PAYLOAD_OFFSET = 0x100000
PRINTF_VA = 0x41E1FE0C
RAMDISK_ADDR = 0x44000000
SECOND_ADDR = 0x40F00000
STAGE2_OFFSET = 0x1000
STAGE2_VA = 0x41D6DCA8
STAGING = 0x45000000
TAG_ADDR = 0x4E000000


class _BootParts(NamedTuple):
    kernel: bytes
    ramdisk: bytes
    cmdline: str
    page_size: int


class _ContainerPayload(NamedTuple):
    payload: bytes
    cmdline: bytes
    stg_ramdisk: int
    klen: int
    ram_len: int
    pay_len: int


class _Stage2Params(NamedTuple):
    pay_len: int
    klen: int
    ram_len: int
    stg_ramdisk: int
    msg_ok_va: int
    msg_err_va: int


def _apply_literal_pool(
    code: bytearray,
    fixups: list[int],
    pool: list[int],
) -> None:
    if len(fixups) != len(pool):
        raise FatalError(message="literal fixup count mismatch")
    pool_start = len(code)
    for idx, (instr_off, value) in enumerate(
        zip(fixups, pool, strict=True),
    ):
        instr_va = STAGE2_VA + instr_off
        pool_entry_va = STAGE2_VA + pool_start + idx * 4
        aligned_pc = (instr_va + 4) & ~3
        rel = pool_entry_va - aligned_pc
        reg = (code[instr_off] >> 8) & 7 if instr_off + 1 < len(code) else 0
        raw = struct.unpack_from("<H", code, instr_off)[0]
        reg = (raw >> 8) & 7
        struct.pack_into(
            "<H",
            code,
            instr_off,
            0x4800 | (reg << 8) | ((rel >> 2) & 0xFF),
        )
        code.extend(struct.pack("<I", value))


def _assemble_container(
    cp: _ContainerPayload,
    lk_region: bytes,
    stage2: bytes,
    hook: bytes,
    slot: str,
) -> bytes:
    image = bytearray(BOOT_SLOT_SIZE)
    image[:8] = CONTAINER_MAGIC
    struct.pack_into(
        "<8I",
        image,
        8,
        KERNEL_SIZE_FIELD,
        KERNEL_ADDR,
        0,
        RAMDISK_ADDR,
        0,
        SECOND_ADDR,
        TAG_ADDR,
        PAGE_SIZE_FIELD,
    )
    struct.pack_into("<II", image, 40, 0, OS_VERSION)
    cmdline_field = 512
    image[64 : 64 + cmdline_field] = cp.cmdline.ljust(
        cmdline_field,
        b"\0",
    )
    image[LK_IMAGE_OFFSET : LK_IMAGE_OFFSET + LK_REGION_SIZE] = lk_region
    image[HOOK_OFFSET : HOOK_OFFSET + len(hook)] = hook
    image[STAGE2_OFFSET : STAGE2_OFFSET + len(stage2)] = stage2
    name = f"boot_{slot}".encode("ascii") + b"\0"
    name_field = 8
    image[NAME_OFFSET : NAME_OFFSET + name_field] = name.ljust(
        name_field,
        b"\0",
    )
    image[PAYLOAD_OFFSET : PAYLOAD_OFFSET + cp.pay_len] = cp.payload
    return bytes(image)


def _build_cmdline(
    source_cmdline: str,
    initrd_addr: int,
    ramdisk_len: int,
    slot: str,
) -> bytes:
    tokens = source_cmdline.split()
    rest = [
        t
        for t in tokens
        if not t.startswith("bootopt=")
        and not t.startswith("initrd=")
        and not t.startswith("androidboot.slot_suffix=")
    ]
    parts = [
        "bootopt=64S3,32N2,32N2",
        f"initrd={initrd_addr:#x},{ramdisk_len:#x}",
        f"androidboot.slot_suffix=_{slot}",
        *rest,
    ]
    cmdline = " ".join(parts).encode("ascii") + b"\0"
    max_cmdline = 512
    if len(cmdline) > max_cmdline:
        raise FatalError(message="boot command line exceeds 512 bytes")
    return cmdline


def _build_hook() -> bytes:
    return _thumb_bl(AUTH_ENTRY_VA, STAGE2_VA)


def _build_literal_pool(params: _Stage2Params) -> list[int]:
    nand_dest = STAGE2_VA - 0x808
    return [
        STAGING,
        params.pay_len,
        nand_dest,
        PAYLOAD_OFFSET,
        G2_SLOT,
        params.klen,
        params.ram_len,
        G1_SLOT,
        params.ram_len,
        G3_SLOT,
        params.stg_ramdisk,
        params.msg_ok_va,
        params.msg_err_va,
    ]


def _build_stage2(
    pay_len: int,
    klen: int,
    ram_len: int,
    stg_ramdisk: int,
) -> bytes:
    code, fixups = _emit_code_body()
    msg_ok_va, msg_err_va = _emit_strings(code)
    params = _Stage2Params(
        klen=klen,
        msg_err_va=msg_err_va,
        msg_ok_va=msg_ok_va,
        pay_len=pay_len,
        ram_len=ram_len,
        stg_ramdisk=stg_ramdisk,
    )
    pool = _build_literal_pool(params)
    _apply_literal_pool(code, fixups, pool)
    max_stage2 = NAME_OFFSET - STAGE2_OFFSET
    if len(code) > max_stage2:
        raise FatalError(message="stage2 exceeds name field boundary")
    return bytes(code)


def _converge_payload(
    parts: _BootParts,
    dtb: bytes,
    slot: str,
) -> _ContainerPayload:
    kernel = parts.kernel
    ramdisk = parts.ramdisk
    kernel_dtb_offset = (len(kernel) + 7) & ~7
    klen_guess = kernel_dtb_offset + len(dtb)
    ram_off_guess = (klen_guess + 0xFFF) & ~0xFFF
    initrd_guess = STAGING + ram_off_guess
    convergence_limit = 4
    for _ in range(convergence_limit):
        candidate = _build_cmdline(
            parts.cmdline,
            initrd_guess,
            len(ramdisk),
            slot,
        )
        patched_dtb = _kill_embedded_fdt(
            patch_bootargs(cmdline=candidate, fdt=dtb),
        )
        klen = kernel_dtb_offset + len(patched_dtb)
        ram_off = (klen + 0xFFF) & ~0xFFF
        stg_ramdisk = STAGING + ram_off
        if stg_ramdisk == initrd_guess:
            payload = (
                kernel
                + bytes(kernel_dtb_offset - len(kernel))
                + patched_dtb
                + bytes(ram_off - klen)
                + ramdisk
            )
            return _ContainerPayload(
                cmdline=candidate,
                klen=klen,
                pay_len=len(payload),
                payload=payload,
                ram_len=len(ramdisk),
                stg_ramdisk=stg_ramdisk,
            )
        initrd_guess = stg_ramdisk
    raise FatalError(message="could not converge initrd address")


def _emit_code_body() -> tuple[bytearray, list[int]]:
    code = bytearray()
    fixups: list[int] = []
    blt_fixup = _emit_nand_call(code, fixups)
    _emit_slot_patches(code, fixups)
    _emit_exit_paths(code, fixups, blt_fixup)
    return code, fixups


def _emit_exit_paths(
    code: bytearray,
    fixups: list[int],
    blt_fixup: int,
) -> None:
    def t16(val: int) -> None:
        code.extend(struct.pack("<H", val))

    def ldr_placeholder(reg: int) -> None:
        fixups.append(len(code))
        t16(0x4800 | (reg << 8))

    ldr_placeholder(0)
    ok_bl_pc = STAGE2_VA + len(code)
    code.extend(_thumb_bl(ok_bl_pc, PRINTF_VA))
    t16(0x2001)
    t16(0xBD10)

    err_va = STAGE2_VA + len(code)
    code[blt_fixup : blt_fixup + 4] = _thumb_blt(
        STAGE2_VA + blt_fixup,
        err_va,
    )

    t16(0x4601)
    ldr_placeholder(0)
    err_bl_pc = STAGE2_VA + len(code)
    code.extend(_thumb_bl(err_bl_pc, PRINTF_VA))
    t16(0x2000)
    t16(0xBD10)


def _emit_nand_call(
    code: bytearray,
    fixups: list[int],
) -> int:
    def t16(val: int) -> None:
        code.extend(struct.pack("<H", val))

    def ldr_placeholder(reg: int) -> None:
        fixups.append(len(code))
        t16(0x4800 | (reg << 8))

    t16(0xB510)
    t16(0xB082)
    ldr_placeholder(0)
    t16(0x9000)
    ldr_placeholder(0)
    t16(0x9001)
    ldr_placeholder(0)
    t16(0x2100)
    ldr_placeholder(2)
    t16(0x2300)
    nand_bl_pc = STAGE2_VA + len(code)
    code.extend(_thumb_bl(nand_bl_pc, NAND_READ_VA))
    t16(0xB002)
    t16(0x2800)
    blt_fixup = len(code)
    code.extend(b"\x00\x00\x00\x00")
    return blt_fixup


def _emit_slot_patches(
    code: bytearray,
    fixups: list[int],
) -> None:
    def t16(val: int) -> None:
        code.extend(struct.pack("<H", val))

    def ldr_placeholder(reg: int) -> None:
        fixups.append(len(code))
        t16(0x4800 | (reg << 8))

    ldr_placeholder(2)
    t16(0x6812)
    t16(0x6812)
    ldr_placeholder(0)
    t16(0x6090)
    ldr_placeholder(0)
    t16(0x60D0)

    ldr_placeholder(2)
    t16(0x6812)
    ldr_placeholder(0)
    t16(0x6010)

    ldr_placeholder(2)
    t16(0x6812)
    ldr_placeholder(0)
    t16(0x6010)


def _emit_strings(code: bytearray) -> tuple[int, int]:
    if len(code) % 2:
        code.append(0)
    msg_ok_va = STAGE2_VA + len(code)
    code.extend(b"M3OK\r\n\0")
    if len(code) % 2:
        code.append(0)
    msg_err_va = STAGE2_VA + len(code)
    code.extend(b"M3E%d\r\n\0")
    if len(code) % 2:
        code.append(0)
    while len(code) % 4:
        code.append(0)
    return msg_ok_va, msg_err_va


def _extract_boot_parts(
    image: bytes,
    kernel_size: int,
    ramdisk_size: int,
    page: int,
) -> _BootParts:
    section = image[page : page + kernel_size]
    mtk_magic = bytes.fromhex("88168858")
    if section[:4] == mtk_magic:
        dsize = struct.unpack_from("<I", section, 4)[0]
        mtk_hdr = 0x200
        kernel = section[mtk_hdr : mtk_hdr + dsize]
    else:
        kernel = section
    zimage_magic = bytes.fromhex("18286f01")
    zimage_min = 0x28
    if len(kernel) < zimage_min:
        raise FatalError(message="boot kernel too small")
    if kernel[0x24:zimage_min] != zimage_magic:
        raise FatalError(message="boot kernel is not an ARM zImage")
    ramdisk_offset = page + ((kernel_size + page - 1) // page) * page
    ramdisk = image[ramdisk_offset : ramdisk_offset + ramdisk_size]
    raw_cmdline = image[64:576].split(b"\0", 1)[0]
    cmdline = raw_cmdline.decode("ascii", errors="replace")
    return _BootParts(
        cmdline=cmdline,
        kernel=kernel,
        page_size=page,
        ramdisk=ramdisk,
    )


def _kill_embedded_fdt(dtb: bytes) -> bytes:
    out = bytearray(dtb)
    pos = 1
    while True:
        idx = out.find(FDT_MAGIC, pos)
        if idx < 0:
            break
        out[idx + 3] ^= 0x01
        pos = idx + 4
    if out[:4] != FDT_MAGIC:
        raise FatalError(message="DTB header corrupted")
    size = struct.unpack_from(">I", out, 4)[0]
    if size != len(out):
        raise FatalError(message="DTB size mismatch after patch")
    if out.find(FDT_MAGIC, 1) >= 0:
        raise FatalError(message="embedded FDT magic still present")
    return bytes(out)


def _select_dtb(kernel: bytes) -> bytes:
    dtbs = appended_dtbs(kernel=kernel)
    for _, dtb in dtbs:
        if b"doebrite" in dtb:
            if len(dtb) > KERNEL_LIMIT:
                raise FatalError(
                    message="doebrite DTB exceeds the scan window",
                )
            return dtb
    raise FatalError(message="no doebrite DTB found in kernel")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _thumb_bl(pc: int, target: int) -> bytes:
    offset = target - (pc + 4)
    s = 1 if offset < 0 else 0
    imm = offset & MASK32
    imm11 = (imm >> 1) & 0x7FF
    imm10 = (imm >> 12) & 0x3FF
    j1 = ((imm >> 23) & 1) ^ s ^ 1
    j2 = ((imm >> 22) & 1) ^ s ^ 1
    hi = 0xF000 | (s << 10) | imm10
    lo = 0xD000 | (j1 << 13) | (j2 << 11) | imm11
    return struct.pack("<HH", hi, lo)


def _thumb_blt(pc: int, target: int) -> bytes:
    offset = target - (pc + 4)
    imm = offset & MASK32
    s = (imm >> 20) & 1
    j1 = (imm >> 19) & 1
    j2 = (imm >> 18) & 1
    imm6 = (imm >> 12) & 0x3F
    imm11 = (imm >> 1) & 0x7FF
    cond = 0xB
    hi = 0xF000 | (s << 10) | (cond << 6) | imm6
    lo = 0x8000 | (j1 << 13) | (j2 << 11) | imm11
    return struct.pack("<HH", hi, lo)


def lk_restore_region(lk: bytes) -> bytes:
    validate_lk(lk)
    region = lk[LK_REGION_OFFSET : LK_REGION_OFFSET + LK_REGION_SIZE]
    if len(region) != LK_REGION_SIZE:
        raise FatalError(message="LK restore region too short")
    return region


def parse_boot_image(image: bytes) -> _BootParts:
    min_header = 0x800
    if len(image) < min_header or image[:8] != CONTAINER_MAGIC:
        raise FatalError(message="not a valid boot image")
    vals = struct.unpack_from("<8I", image, 8)
    kernel_size = vals[0]
    ramdisk_size = vals[2]
    page = vals[7]
    valid_pages = {0x800, 0x1000, 0x2000, 0x4000}
    if page not in valid_pages:
        raise FatalError(message=f"unsupported page size {page}")
    return _extract_boot_parts(image, kernel_size, ramdisk_size, page)


def validate_lk(lk: bytes) -> bytes:
    if len(lk) < LK_REGION_OFFSET + LK_DSIZE:
        raise FatalError(message="LK partition too short")
    magic, dsize = struct.unpack_from("<II", lk, 0)
    if magic != LK_MAGIC:
        raise FatalError(message=f"unexpected LK magic {magic:#x}")
    if dsize != LK_DSIZE:
        raise FatalError(message=f"unexpected LK body size {dsize}")
    body = lk[LK_REGION_OFFSET : LK_REGION_OFFSET + dsize]
    if _sha256(body) != LK_BODY_SHA256:
        raise FatalError(message="LK body hash mismatch")
    return body


def wrap_boot_image(
    *,
    boot_img: bytes,
    lk_bytes: bytes,
    slot: str,
) -> bytes:
    if slot not in {"a", "b"}:
        raise FatalError(message=f"invalid doebrite slot: {slot!r}")
    lk_region = lk_restore_region(lk_bytes)
    parts = parse_boot_image(boot_img)
    dtb = _select_dtb(parts.kernel)
    cp = _converge_payload(parts, dtb, slot)
    if cp.klen > KERNEL_LIMIT:
        raise FatalError(message="kernel+DTB exceeds limit")
    if PAYLOAD_OFFSET + cp.pay_len > BOOT_SLOT_SIZE:
        raise FatalError(message="payload exceeds the boot slot")
    stage2 = _build_stage2(
        cp.pay_len,
        cp.klen,
        cp.ram_len,
        cp.stg_ramdisk,
    )
    hook = _build_hook()
    return _assemble_container(cp, lk_region, stage2, hook, slot)
