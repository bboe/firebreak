from __future__ import annotations

import hashlib
import struct

import pytest

from firebreak.formats.mt8167 import doebrite_wrap
from firebreak.formats.mt8167.bundle import FDT_MAGIC
from firebreak.ui import FatalError

_BootParts = doebrite_wrap._BootParts  # ruff: ignore[private-member-access]
_ContainerPayload = doebrite_wrap._ContainerPayload  # ruff: ignore[private-member-access]
_Stage2Params = doebrite_wrap._Stage2Params  # ruff: ignore[private-member-access]
_apply_literal_pool = doebrite_wrap._apply_literal_pool  # ruff: ignore[private-member-access]
_assemble_container = doebrite_wrap._assemble_container  # ruff: ignore[private-member-access]
_build_cmdline = doebrite_wrap._build_cmdline  # ruff: ignore[private-member-access]
_build_hook = doebrite_wrap._build_hook  # ruff: ignore[private-member-access]
_build_literal_pool = doebrite_wrap._build_literal_pool  # ruff: ignore[private-member-access]
_build_stage2 = doebrite_wrap._build_stage2  # ruff: ignore[private-member-access]
_converge_payload = doebrite_wrap._converge_payload  # ruff: ignore[private-member-access]
_emit_code_body = doebrite_wrap._emit_code_body  # ruff: ignore[private-member-access]
_emit_exit_paths = doebrite_wrap._emit_exit_paths  # ruff: ignore[private-member-access]
_emit_nand_call = doebrite_wrap._emit_nand_call  # ruff: ignore[private-member-access]
_emit_slot_patches = doebrite_wrap._emit_slot_patches  # ruff: ignore[private-member-access]
_emit_strings = doebrite_wrap._emit_strings  # ruff: ignore[private-member-access]
_kill_embedded_fdt = doebrite_wrap._kill_embedded_fdt  # ruff: ignore[private-member-access]
_select_dtb = doebrite_wrap._select_dtb  # ruff: ignore[private-member-access]
_thumb_bl = doebrite_wrap._thumb_bl  # ruff: ignore[private-member-access]
_thumb_blt = doebrite_wrap._thumb_blt  # ruff: ignore[private-member-access]


def _make_boot_image(
    *,
    cmdline: str = "console=ttyS0",
    kernel: bytes | None = None,
    page: int = 0x800,
    ramdisk: bytes = b"\x1f\x8b\x08" + b"\x00" * 61,
    with_mtk: bool = True,
) -> bytes:
    if kernel is None:
        kernel = _make_zimage(0x100)
    if with_mtk:
        mtk_hdr = bytearray(0x200)
        mtk_hdr[:4] = bytes.fromhex("88168858")
        struct.pack_into("<I", mtk_hdr, 4, len(kernel))
        kernel_section = bytes(mtk_hdr) + kernel
    else:
        kernel_section = kernel
    kernel_size = len(kernel_section)
    ramdisk_size = len(ramdisk)

    def align(n: int) -> int:
        return ((n + page - 1) // page) * page

    ramdisk_off = page + align(kernel_size)
    total = ramdisk_off + ramdisk_size
    image = bytearray(total + page)
    image[:8] = b"ANDROID!"
    struct.pack_into(
        "<8I",
        image,
        8,
        kernel_size,
        0x40008000,
        ramdisk_size,
        0x44000000,
        0,
        0x40F00000,
        0x4E000000,
        page,
    )
    cmd_bytes = cmdline.encode("ascii") + b"\0"
    image[64 : 64 + len(cmd_bytes)] = cmd_bytes
    image[page : page + len(kernel_section)] = kernel_section
    image[ramdisk_off : ramdisk_off + ramdisk_size] = ramdisk
    return bytes(image)


def _make_dtb(*, content: bytes = b"doebrite", size: int = 64) -> bytes:
    body = bytearray(max(size, 8))
    body[:4] = FDT_MAGIC
    struct.pack_into(">I", body, 4, len(body))
    offset = 8
    if offset + len(content) <= len(body):
        body[offset : offset + len(content)] = content
    return bytes(body)


def _make_lk(*, body: bytes | None = None) -> bytes:
    if body is None:
        body = _make_lk_body()
    header = struct.pack("<II", doebrite_wrap.LK_MAGIC, doebrite_wrap.LK_DSIZE)
    padding = bytes(doebrite_wrap.LK_REGION_OFFSET - len(header))
    return header + padding + body


def _make_lk_body() -> bytes:
    return b"\xab" * doebrite_wrap.LK_DSIZE


def _make_zimage(size: int = 0x100) -> bytes:
    kernel = bytearray(max(size, 0x28))
    kernel[0x24:0x28] = bytes.fromhex("18286f01")
    return bytes(kernel)


def test_apply_literal_pool_patches_instructions() -> None:
    code = bytearray(b"\x00\x48\x00\x48")
    fixups = [0, 2]
    pool = [0xDEADBEEF, 0xCAFEBABE]
    _apply_literal_pool(code, fixups, pool)
    assert len(code) == 4 + 8
    val1 = struct.unpack_from("<I", code, 4)[0]
    val2 = struct.unpack_from("<I", code, 8)[0]
    assert val1 == 0xDEADBEEF
    assert val2 == 0xCAFEBABE


def test_apply_literal_pool_rejects_mismatch() -> None:
    code = bytearray(b"\x00\x48" * 2)
    with pytest.raises(FatalError, match="fixup count mismatch"):
        _apply_literal_pool(code, [0, 2], [1, 2, 3])


def test_assemble_container_places_regions() -> None:
    payload = b"\xaa" * 256
    cp = _ContainerPayload(
        cmdline=b"test\0",
        klen=0x100,
        pay_len=len(payload),
        payload=payload,
        ram_len=0x100,
        stg_ramdisk=0x45001000,
    )
    lk_region = b"\xbb" * doebrite_wrap.LK_REGION_SIZE
    stage2 = b"\xcc" * 64
    hook = b"\xdd" * 4
    result = _assemble_container(cp, lk_region, stage2, hook, "a")
    assert len(result) == doebrite_wrap.BOOT_SLOT_SIZE
    assert result[:8] == b"ANDROID!"
    lk_s = doebrite_wrap.LK_IMAGE_OFFSET
    hk_s = doebrite_wrap.HOOK_OFFSET
    assert result[lk_s:hk_s] == lk_region[: hk_s - lk_s]
    assert result[hk_s : hk_s + 4] == hook
    lk_e = lk_s + doebrite_wrap.LK_REGION_SIZE
    assert result[hk_s + 4 : lk_e] == lk_region[hk_s + 4 - lk_s :]
    assert (
        result[doebrite_wrap.STAGE2_OFFSET : doebrite_wrap.STAGE2_OFFSET + 64] == stage2
    )
    assert (
        result[doebrite_wrap.NAME_OFFSET : doebrite_wrap.NAME_OFFSET + 6] == b"boot_a"
    )
    assert (
        result[
            doebrite_wrap.PAYLOAD_OFFSET : doebrite_wrap.PAYLOAD_OFFSET + len(payload)
        ]
        == payload
    )
    assert struct.unpack_from("<I", result, 8)[0] == (doebrite_wrap.KERNEL_SIZE_FIELD)
    assert struct.unpack_from("<I", result, 36)[0] == (doebrite_wrap.PAGE_SIZE_FIELD)


def test_assemble_container_slot_b() -> None:
    cp = _ContainerPayload(
        cmdline=b"x\0",
        klen=0,
        pay_len=16,
        payload=b"\x00" * 16,
        ram_len=0,
        stg_ramdisk=0,
    )
    result = _assemble_container(
        cp,
        b"\x00" * doebrite_wrap.LK_REGION_SIZE,
        b"\x00" * 4,
        b"\x00" * 4,
        "b",
    )
    name_start = doebrite_wrap.NAME_OFFSET
    assert result[name_start : name_start + 6] == b"boot_b"


def test_build_cmdline_basic() -> None:
    result = _build_cmdline(
        "console=ttyS0",
        0x45001000,
        0x800,
        "a",
    )
    assert b"bootopt=64S3,32N2,32N2" in result
    assert b"initrd=0x45001000,0x800" in result
    assert b"androidboot.slot_suffix=_a" in result
    assert b"console=ttyS0" in result
    assert result.endswith(b"\0")


def test_build_cmdline_rejects_too_long() -> None:
    source = "x" * 600
    with pytest.raises(FatalError, match="exceeds 512 bytes"):
        _build_cmdline(source, 0x1000, 0x100, "a")


def test_build_cmdline_strips_existing_tokens() -> None:
    source = "bootopt=old initrd=old androidboot.slot_suffix=_b keep"
    result = _build_cmdline(source, 0x1000, 0x100, "a")
    assert b"bootopt=old" not in result
    assert b"initrd=old" not in result
    assert b"slot_suffix=_b" not in result
    assert b"keep" in result


def test_build_hook_returns_four_bytes() -> None:
    hook = _build_hook()
    assert len(hook) == 4


def test_build_literal_pool_has_thirteen_entries() -> None:
    params = _Stage2Params(
        klen=0x800,
        msg_err_va=0x41D6DD08,
        msg_ok_va=0x41D6DD00,
        pay_len=0x1000,
        ram_len=0x400,
        stg_ramdisk=0x45001000,
    )
    pool = _build_literal_pool(params)
    expected_entries = 13
    assert len(pool) == expected_entries
    assert pool[0] == doebrite_wrap.STAGING
    assert pool[1] == 0x1000
    assert pool[3] == doebrite_wrap.PAYLOAD_OFFSET
    assert pool[4] == doebrite_wrap.G2_SLOT
    assert pool[5] == 0x800
    assert pool[6] == 0x400
    assert pool[7] == doebrite_wrap.G1_SLOT
    assert pool[8] == 0x400
    assert pool[9] == doebrite_wrap.G3_SLOT
    assert pool[10] == 0x45001000
    assert pool[11] == 0x41D6DD00
    assert pool[12] == 0x41D6DD08


def test_build_stage2_produces_binary() -> None:
    result = _build_stage2(
        0x2000,
        0x1000,
        0x800,
        0x45002000,
    )
    assert isinstance(result, bytes)
    assert len(result) > 0
    max_size = doebrite_wrap.NAME_OFFSET - doebrite_wrap.STAGE2_OFFSET
    assert len(result) <= max_size
    assert b"M3OK\r\n" in result
    assert b"M3E%d\r\n" in result


def test_build_stage2_starts_with_push() -> None:
    result = _build_stage2(
        0x2000,
        0x1000,
        0x800,
        0x45002000,
    )
    assert result[:2] == struct.pack("<H", 0xB510)


def test_converge_payload_converges(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kernel = _make_zimage(0x200)
    ramdisk = b"\x1f\x8b" + b"\x00" * 62
    dtb = _make_dtb(content=b"doebrite", size=128)
    parts = _BootParts(
        cmdline="console=ttyS0",
        kernel=kernel,
        page_size=0x800,
        ramdisk=ramdisk,
    )
    monkeypatch.setattr(
        doebrite_wrap,
        "patch_bootargs",
        lambda **_: dtb,
    )
    monkeypatch.setattr(
        doebrite_wrap,
        "_kill_embedded_fdt",
        lambda d: d,
    )
    cp = _converge_payload(parts, dtb, "a")
    assert cp.ram_len == len(ramdisk)
    assert cp.pay_len == len(cp.payload)
    assert cp.klen > 0


def test_converge_payload_fails_on_no_convergence(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kernel = _make_zimage(0x200)
    ramdisk = b"\x1f\x8b" + b"\x00" * 62
    dtb = _make_dtb(content=b"doebrite", size=128)
    parts = _BootParts(
        cmdline="console=ttyS0",
        kernel=kernel,
        page_size=0x800,
        ramdisk=ramdisk,
    )
    call_count = 0

    def growing_dtb(**_: object) -> bytes:
        nonlocal call_count
        call_count += 1
        return _make_dtb(
            content=b"doebrite",
            size=128 + call_count * 0x2000,
        )

    monkeypatch.setattr(doebrite_wrap, "patch_bootargs", growing_dtb)
    monkeypatch.setattr(
        doebrite_wrap,
        "_kill_embedded_fdt",
        lambda d: d,
    )
    with pytest.raises(FatalError, match="could not converge"):
        _converge_payload(parts, dtb, "a")


def test_emit_code_body_produces_fixups() -> None:
    code, fixups = _emit_code_body()
    assert len(code) > 0
    expected_fixups = 13
    assert len(fixups) == expected_fixups
    assert all(0 <= f < len(code) for f in fixups)
    assert code[:2] == struct.pack("<H", 0xB510)


def test_emit_exit_paths_patches_blt() -> None:
    code = bytearray(b"\x00" * 40)
    fixups: list[int] = []
    blt_fixup = 30
    code[blt_fixup : blt_fixup + 4] = b"\x00\x00\x00\x00"
    _emit_exit_paths(code, fixups, blt_fixup)
    exit_fixups = 2
    assert len(fixups) == exit_fixups
    patched = code[blt_fixup : blt_fixup + 4]
    assert patched != b"\x00\x00\x00\x00"


def test_emit_nand_call_returns_blt_fixup() -> None:
    code = bytearray()
    fixups: list[int] = []
    blt_fixup = _emit_nand_call(code, fixups)
    assert blt_fixup > 0
    assert blt_fixup < len(code)
    nand_call_fixups = 4
    assert len(fixups) == nand_call_fixups


def test_emit_slot_patches_adds_fixups() -> None:
    code = bytearray()
    fixups: list[int] = []
    _emit_slot_patches(code, fixups)
    slot_fixups = 7
    assert len(fixups) == slot_fixups
    assert len(code) > 0


def test_emit_strings_appends_markers() -> None:
    code = bytearray(b"\x00" * 20)
    ok_va, err_va = _emit_strings(code)
    assert ok_va > doebrite_wrap.STAGE2_VA
    assert err_va > ok_va
    data = bytes(code[20:])
    assert b"M3OK\r\n" in data
    assert b"M3E%d\r\n" in data


def test_kill_embedded_fdt_no_embedded() -> None:
    dtb = _make_dtb(content=b"clean", size=32)
    result = _kill_embedded_fdt(dtb)
    assert result == dtb


def test_kill_embedded_fdt_rejects_corrupted_header() -> None:
    dtb = bytearray(32)
    dtb[:4] = b"\x00\x00\x00\x00"
    struct.pack_into(">I", dtb, 4, 32)
    with pytest.raises(FatalError, match="DTB header corrupted"):
        _kill_embedded_fdt(bytes(dtb))


def test_kill_embedded_fdt_rejects_size_mismatch() -> None:
    dtb = bytearray(32)
    dtb[:4] = FDT_MAGIC
    struct.pack_into(">I", dtb, 4, 999)
    with pytest.raises(FatalError, match="DTB size mismatch"):
        _kill_embedded_fdt(bytes(dtb))


def test_kill_embedded_fdt_removes_inner_magic() -> None:
    inner = _make_dtb(content=b"inner", size=16)
    combined_size = 8 + len(inner) + 8
    dtb = bytearray(combined_size)
    dtb[:4] = FDT_MAGIC
    struct.pack_into(">I", dtb, 4, len(dtb))
    dtb[8 : 8 + len(inner)] = inner
    result = _kill_embedded_fdt(bytes(dtb))
    assert result[:4] == FDT_MAGIC
    assert result.find(FDT_MAGIC, 1) < 0


def test_lk_restore_region_returns_region(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = _make_lk_body()
    sha = hashlib.sha256(body).hexdigest()
    monkeypatch.setattr(doebrite_wrap, "LK_BODY_SHA256", sha)
    lk = _make_lk(body=body)
    region = doebrite_wrap.lk_restore_region(lk)
    assert len(region) == doebrite_wrap.LK_REGION_SIZE
    expected = lk[
        doebrite_wrap.LK_REGION_OFFSET : doebrite_wrap.LK_REGION_OFFSET
        + doebrite_wrap.LK_REGION_SIZE
    ]
    assert region == expected


def test_parse_boot_image_all_valid_page_sizes() -> None:
    for page in (0x800, 0x1000, 0x2000, 0x4000):
        image = _make_boot_image(page=page)
        parts = doebrite_wrap.parse_boot_image(image)
        assert parts.page_size == page


def test_parse_boot_image_rejects_bad_magic() -> None:
    image = bytearray(0x2000)
    image[:8] = b"NOTANDRD"
    struct.pack_into("<I", image, 36, 0x800)
    with pytest.raises(FatalError, match="not a valid boot image"):
        doebrite_wrap.parse_boot_image(bytes(image))


def test_parse_boot_image_rejects_bad_page_size() -> None:
    image = bytearray(0x2000)
    image[:8] = b"ANDROID!"
    struct.pack_into("<I", image, 36, 0x3000)
    with pytest.raises(FatalError, match="unsupported page size"):
        doebrite_wrap.parse_boot_image(bytes(image))


def test_parse_boot_image_rejects_non_zimage() -> None:
    kernel = bytearray(0x100)
    kernel[0x24:0x28] = b"\x00\x00\x00\x00"
    image = _make_boot_image(kernel=bytes(kernel), with_mtk=False)
    with pytest.raises(FatalError, match="not an ARM zImage"):
        doebrite_wrap.parse_boot_image(image)


def test_parse_boot_image_rejects_small_kernel() -> None:
    image = bytearray(0x2000)
    image[:8] = b"ANDROID!"
    struct.pack_into("<I", image, 8, 0x10)
    struct.pack_into("<I", image, 36, 0x800)
    with pytest.raises(FatalError, match="boot kernel too small"):
        doebrite_wrap.parse_boot_image(bytes(image))


def test_parse_boot_image_rejects_too_small() -> None:
    with pytest.raises(FatalError, match="not a valid boot image"):
        doebrite_wrap.parse_boot_image(b"\x00" * 10)


def test_parse_boot_image_with_mtk_header() -> None:
    image = _make_boot_image(with_mtk=True)
    parts = doebrite_wrap.parse_boot_image(image)
    assert parts.page_size == 0x800
    assert len(parts.kernel) > 0
    assert parts.kernel[0x24:0x28] == bytes.fromhex("18286f01")
    assert len(parts.ramdisk) > 0
    assert parts.cmdline == "console=ttyS0"


def test_parse_boot_image_without_mtk_header() -> None:
    image = _make_boot_image(with_mtk=False)
    parts = doebrite_wrap.parse_boot_image(image)
    assert parts.kernel[0x24:0x28] == bytes.fromhex("18286f01")


def test_select_dtb_finds_doebrite(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dtb = _make_dtb(content=b"doebrite")
    monkeypatch.setattr(
        doebrite_wrap,
        "appended_dtbs",
        lambda **_: [(0, dtb)],
    )
    result = _select_dtb(b"kernel")
    assert result == dtb


def test_select_dtb_rejects_no_doebrite(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dtb = _make_dtb(content=b"crumpet")
    monkeypatch.setattr(
        doebrite_wrap,
        "appended_dtbs",
        lambda **_: [(0, dtb)],
    )
    with pytest.raises(FatalError, match="no doebrite DTB"):
        _select_dtb(b"kernel")


def test_select_dtb_rejects_oversized(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dtb = _make_dtb(
        content=b"doebrite",
        size=doebrite_wrap.KERNEL_LIMIT + 1,
    )
    monkeypatch.setattr(
        doebrite_wrap,
        "appended_dtbs",
        lambda **_: [(0, dtb)],
    )
    with pytest.raises(FatalError, match="exceeds the scan window"):
        _select_dtb(b"kernel")


def test_thumb_bl_backward_sets_sign_bit() -> None:
    result = _thumb_bl(0x2000, 0x1000)
    assert len(result) == 4
    hi = struct.unpack_from("<H", result, 0)[0]
    assert hi & 0x0400


def test_thumb_bl_forward_produces_four_bytes() -> None:
    result = _thumb_bl(0x1000, 0x2000)
    assert len(result) == 4
    hi, lo = struct.unpack("<HH", result)
    assert hi & 0xF800 == 0xF000
    assert lo & 0xD000 == 0xD000


def test_thumb_bl_roundtrip_identity() -> None:
    pc = 0x41E00F58
    target = 0x41D6DCA8
    encoded = _thumb_bl(pc, target)
    hi, lo = struct.unpack("<HH", encoded)
    s = (hi >> 10) & 1
    imm10 = hi & 0x3FF
    j1 = (lo >> 13) & 1
    j2 = (lo >> 11) & 1
    imm11 = lo & 0x7FF
    i1 = ~(j1 ^ s) & 1
    i2 = ~(j2 ^ s) & 1
    imm32 = (s << 24) | (i1 << 23) | (i2 << 22) | (imm10 << 12) | (imm11 << 1)
    if s:
        imm32 |= 0xFE000000
    assert (pc + 4 + imm32) & doebrite_wrap.MASK32 == target


def test_thumb_blt_produces_four_bytes() -> None:
    result = _thumb_blt(0x1000, 0x1020)
    assert len(result) == 4
    hi, lo = struct.unpack("<HH", result)
    assert hi & 0xF800 == 0xF000
    assert lo & 0xC000 == 0x8000
    cond = (hi >> 6) & 0xF
    assert cond == 0xB


def test_validate_lk_accepts_valid(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = _make_lk_body()
    sha = hashlib.sha256(body).hexdigest()
    monkeypatch.setattr(doebrite_wrap, "LK_BODY_SHA256", sha)
    lk = _make_lk(body=body)
    result = doebrite_wrap.validate_lk(lk)
    assert result == body


def test_validate_lk_rejects_bad_dsize() -> None:
    lk = struct.pack("<II", doebrite_wrap.LK_MAGIC, 999)
    lk += bytes(doebrite_wrap.LK_REGION_OFFSET + doebrite_wrap.LK_DSIZE)
    with pytest.raises(FatalError, match="unexpected LK body size"):
        doebrite_wrap.validate_lk(lk)


def test_validate_lk_rejects_bad_hash() -> None:
    lk = _make_lk()
    with pytest.raises(FatalError, match="hash mismatch"):
        doebrite_wrap.validate_lk(lk)


def test_validate_lk_rejects_bad_magic() -> None:
    lk = struct.pack("<II", 0xDEAD, doebrite_wrap.LK_DSIZE)
    lk += bytes(doebrite_wrap.LK_REGION_OFFSET + doebrite_wrap.LK_DSIZE)
    with pytest.raises(FatalError, match="unexpected LK magic"):
        doebrite_wrap.validate_lk(lk)


def test_validate_lk_rejects_short() -> None:
    with pytest.raises(FatalError, match="too short"):
        doebrite_wrap.validate_lk(b"\x00" * 10)


def test_wrap_boot_image_full_flow(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = _make_lk_body()
    sha = hashlib.sha256(body).hexdigest()
    monkeypatch.setattr(doebrite_wrap, "LK_BODY_SHA256", sha)
    lk = _make_lk(body=body)

    kernel = _make_zimage(0x200)
    boot_img = _make_boot_image(kernel=kernel)
    dtb = _make_dtb(content=b"doebrite", size=128)

    monkeypatch.setattr(
        doebrite_wrap,
        "appended_dtbs",
        lambda **_: [(0, dtb)],
    )
    monkeypatch.setattr(
        doebrite_wrap,
        "patch_bootargs",
        lambda **_: dtb,
    )
    monkeypatch.setattr(
        doebrite_wrap,
        "_kill_embedded_fdt",
        lambda d: d,
    )
    result = doebrite_wrap.wrap_boot_image(
        boot_img=boot_img,
        lk_bytes=lk,
        slot="a",
    )
    assert len(result) == doebrite_wrap.BOOT_SLOT_SIZE
    assert result[:8] == b"ANDROID!"
    s2_start = doebrite_wrap.STAGE2_OFFSET
    assert result[s2_start : s2_start + 2] == struct.pack(
        "<H",
        0xB510,
    )


def test_wrap_boot_image_rejects_invalid_slot() -> None:
    with pytest.raises(FatalError, match="invalid doebrite slot"):
        doebrite_wrap.wrap_boot_image(
            boot_img=b"",
            lk_bytes=b"",
            slot="c",
        )


def test_wrap_boot_image_rejects_oversized_klen(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = _make_lk_body()
    sha = hashlib.sha256(body).hexdigest()
    monkeypatch.setattr(doebrite_wrap, "LK_BODY_SHA256", sha)
    lk = _make_lk(body=body)
    boot_img = _make_boot_image()
    dtb = _make_dtb(content=b"doebrite", size=128)
    monkeypatch.setattr(
        doebrite_wrap,
        "appended_dtbs",
        lambda **_: [(0, dtb)],
    )
    monkeypatch.setattr(
        doebrite_wrap,
        "patch_bootargs",
        lambda **_: dtb,
    )
    monkeypatch.setattr(
        doebrite_wrap,
        "_kill_embedded_fdt",
        lambda d: d,
    )
    over = doebrite_wrap.KERNEL_LIMIT + 1
    monkeypatch.setattr(
        doebrite_wrap,
        "_converge_payload",
        lambda *_a, **_k: _ContainerPayload(
            cmdline=b"x\0",
            klen=over,
            pay_len=over,
            payload=b"\x00" * over,
            ram_len=0,
            stg_ramdisk=0,
        ),
    )
    with pytest.raises(FatalError, match=r"kernel.DTB exceeds"):
        doebrite_wrap.wrap_boot_image(
            boot_img=boot_img,
            lk_bytes=lk,
            slot="a",
        )


def test_wrap_boot_image_rejects_oversized_payload(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = _make_lk_body()
    sha = hashlib.sha256(body).hexdigest()
    monkeypatch.setattr(doebrite_wrap, "LK_BODY_SHA256", sha)
    lk = _make_lk(body=body)
    boot_img = _make_boot_image()
    dtb = _make_dtb(content=b"doebrite", size=128)
    monkeypatch.setattr(
        doebrite_wrap,
        "appended_dtbs",
        lambda **_: [(0, dtb)],
    )
    slot_size = doebrite_wrap.BOOT_SLOT_SIZE
    over = slot_size - doebrite_wrap.PAYLOAD_OFFSET + 1
    monkeypatch.setattr(
        doebrite_wrap,
        "_converge_payload",
        lambda *_a, **_k: _ContainerPayload(
            cmdline=b"x\0",
            klen=0x100,
            pay_len=over,
            payload=b"\x00" * over,
            ram_len=0,
            stg_ramdisk=0,
        ),
    )
    with pytest.raises(FatalError, match="payload exceeds"):
        doebrite_wrap.wrap_boot_image(
            boot_img=boot_img,
            lk_bytes=lk,
            slot="a",
        )
