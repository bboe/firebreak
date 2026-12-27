from __future__ import annotations

import gzip
import struct

import pytest

from firebreak.formats.mt8167 import bundle
from firebreak.ui import FatalError


def board_fdt(*, board: str = "crumpet", reg: bytes | None = None) -> bytes:
    compatible, model = bundle.BOARD_IDENTITY[board]
    return make_fdt(
        {"compatible": compatible, "model": model},
        {
            "chosen": {"bootargs": b"placeholder\0"},
            "memory": {"reg": reg if reg is not None else bundle.MEMORY_MAPS[0]},
        },
    )


def kernel_with(fdt: bytes = b"", *, size: int = 0x120000) -> bytes:
    kernel = bytearray(size)
    kernel[0x24:0x28] = bundle.ZIMAGE_MAGIC
    if fdt:
        kernel[0x110000 : 0x110000 + len(fdt)] = fdt
    return bytes(kernel)


def make_fdt(
    root_props: dict[str, bytes], children: dict[str, dict[str, bytes]]
) -> bytes:
    strings = bytearray()
    offsets: dict[str, int] = {}

    def name_offset(key: str) -> int:
        if key not in offsets:
            offsets[key] = len(strings)
            strings.extend(key.encode("ascii") + b"\0")
        return offsets[key]

    body = bytearray()

    def pad(data: bytes) -> bytes:
        return data + bytes((-len(data)) % 4)

    def node(
        name: str, props: dict[str, bytes], kids: dict[str, dict[str, bytes]]
    ) -> None:
        body.extend(struct.pack(">I", 1))
        body.extend(pad(name.encode("ascii") + b"\0"))
        for key, value in props.items():
            body.extend(struct.pack(">III", 3, len(value), name_offset(key)))
            body.extend(pad(value))
        for child_name, child_props in kids.items():
            node(child_name, child_props, {})
        body.extend(struct.pack(">I", 2))

    node("", root_props, children)
    body.extend(struct.pack(">I", 9))
    off_rsv = 40
    off_struct = off_rsv + 16
    off_strings = off_struct + len(body)
    total = off_strings + len(strings)
    header = struct.pack(
        ">10I",
        0xD00DFEED,
        total,
        off_struct,
        off_strings,
        off_rsv,
        17,
        16,
        0,
        len(strings),
        len(body),
    )
    return header + bytes(16) + bytes(body) + bytes(strings)


def test_appended_dtbs_needs_at_least_one() -> None:
    with pytest.raises(FatalError, match="no FDTs"):
        bundle.appended_dtbs(kernel=bytes(0x1000))


def test_boot_cmdline_adds_readonly_only_when_asked() -> None:
    plain = bundle.boot_cmdline(ramdisk_size=0x10, readonly=False, slot="a")
    locked = bundle.boot_cmdline(ramdisk_size=0x10, readonly=True, slot="b")
    assert b"echo.readonly=1" not in plain
    assert b"slot_suffix=_a" in plain
    assert locked.endswith(b"echo.readonly=1\0")


def test_build_rejects_a_kernel_that_is_not_a_zimage() -> None:
    kernel = bytearray(kernel_with())
    kernel[0x24:0x28] = b"\0\0\0\0"
    with pytest.raises(FatalError, match="not an ARM zImage"):
        bundle.build(
            fdt=board_fdt(),
            kernel=bytes(kernel),
            ramdisk=bundle.minimal_ramdisk(),
            readonly=False,
            slot="a",
        )


def test_build_rejects_a_ramdisk_that_is_not_gzip() -> None:
    with pytest.raises(FatalError, match="invalid recovery ramdisk"):
        bundle.build(
            fdt=board_fdt(),
            kernel=kernel_with(),
            ramdisk=b"not gzip",
            readonly=False,
            slot="a",
        )


def test_build_rejects_an_undersized_kernel() -> None:
    with pytest.raises(FatalError, match="kernel size out of bounds"):
        bundle.build(
            fdt=board_fdt(),
            kernel=kernel_with(size=0x1000),
            ramdisk=bundle.minimal_ramdisk(),
            readonly=False,
            slot="a",
        )


def test_capture_payload_inserts_placeholders() -> None:
    fdt = board_fdt()
    capture_fdt, cmdline, stage = bundle.capture_payload(
        fdt=fdt, ramdisk_size=4096, readonly=True, slot="a"
    )
    assert b"\xa5" * bundle.CAPTURE_SIZE in capture_fdt
    assert bundle.DEVINFO_PLACEHOLDER in capture_fdt
    assert bundle.ATAG_PLACEHOLDER in capture_fdt
    assert f"{bundle.RAMDISK_CAPTURE_ADDR:#x}".encode() in cmdline
    assert len(stage) == bundle.STAGE_SIZE


def test_lk_capture_stage_embeds_addresses() -> None:
    addr_cap, addr_dev, addr_args = 0x45981234, 0x45982345, 0x45983456
    stage = bundle.lk_capture_stage(
        args_addr=addr_args, capture_addr=addr_cap, devinfo_addr=addr_dev
    )
    base = bundle.lk_capture_stage(
        args_addr=0xAA550300, capture_addr=0xAA550100, devinfo_addr=0xAA550200
    )
    assert (
        stage[bundle.DEST_MOVW_OFF : bundle.DEST_MOVW_OFF + 4]
        != (base[bundle.DEST_MOVW_OFF : bundle.DEST_MOVW_OFF + 4])
    )
    assert struct.unpack_from("<I", stage, bundle.POOL_ARGS_A_OFF)[0] == addr_args
    assert struct.unpack_from("<I", stage, bundle.POOL_ARGS_B_OFF)[0] == addr_args & ~31
    assert (
        struct.unpack_from("<I", stage, bundle.POOL_ARGS_END_OFF)[0] == addr_args + 1024
    )


def test_lk_capture_stage_is_pinned() -> None:
    stage = bundle.lk_capture_stage(
        args_addr=0x45980300, capture_addr=0x45980100, devinfo_addr=0x45980200
    )
    assert len(stage) == bundle.STAGE_SIZE


def test_minimal_ramdisk_is_a_gzip_newc_archive() -> None:
    raw = gzip.decompress(bundle.minimal_ramdisk())
    assert raw[:6] == b"070701"
    assert b"default.prop" in raw
    assert b"TRAILER!!!" in raw


def test_mtk_header_marks_the_kernel() -> None:
    header = bundle.mtk_header(kernel=kernel_with())
    assert header[:4] == struct.pack("<I", 0x58881688)
    assert header[8:14] == b"KERNEL"
    with pytest.raises(FatalError, match="kernel size out of bounds"):
        bundle.mtk_header(kernel=b"\0" * 0x100)


def test_patch_bootargs_needs_chosen() -> None:
    with pytest.raises(FatalError, match="no /chosen/bootargs"):
        bundle.patch_bootargs(cmdline=b"x\0", fdt=make_fdt({}, {}))


def test_patch_bootargs_replaces_bootargs() -> None:
    new_cmd = b"androidboot.test=1\0"
    fdt = make_fdt(
        {}, {"chosen": {"bootargs": b"placeholder\0"}, "memory": {"reg": b"\0" * 16}}
    )
    result = bundle.patch_bootargs(cmdline=new_cmd, fdt=fdt)
    nodes = bundle.fdt_properties(data=result)
    assert nodes["/chosen"]["bootargs"] == new_cmd


def test_patch_memory_249m_needs_a_memory_reg() -> None:
    with pytest.raises(FatalError, match="missing /memory reg"):
        bundle.patch_memory_249m(fdt=make_fdt({}, {"chosen": {"bootargs": b"x\0"}}))


def test_patch_memory_249m_rejects_an_unknown_map() -> None:
    fdt = make_fdt({}, {"memory": {"reg": struct.pack(">QQ", 0, 0)}})
    with pytest.raises(FatalError, match="unexpected physical memory map"):
        bundle.patch_memory_249m(fdt=fdt)


def test_patch_memory_249m_rewrites_each_known_map() -> None:
    for reg in bundle.MEMORY_MAPS:
        fdt = make_fdt({}, {"memory": {"reg": reg}})
        patched = bundle.patch_memory_249m(fdt=fdt)
        assert bundle.fdt_properties(data=patched)["/memory"]["reg"] == (
            bundle.MEMORY_PATCHED
        )


def test_recovery_bundle_matches_the_android_layout() -> None:
    kernel = kernel_with(board_fdt())
    image = bundle.recovery_bundle(
        board="crumpet",
        kernel=kernel,
        ramdisk=bundle.minimal_ramdisk(),
        readonly=True,
        slot="b",
    )
    assert image[:8] == b"ANDROID!"
    assert image[48:64] == b"crumpet-recovery"
    assert image[64:576].split(b"\0")[0].endswith(b"echo.readonly=1")
    stage_region = image[bundle.STAGE_OFF : bundle.STAGE_OFF + bundle.STAGE_SIZE]
    assert stage_region != bytes(bundle.STAGE_SIZE)
    fdt_region = image[bundle.FDT_OFF : bundle.FDT_OFF + 0x20000]
    assert b"\xa5" * bundle.CAPTURE_SIZE in fdt_region
    assert bundle.DEVINFO_PLACEHOLDER in fdt_region
    assert bundle.ATAG_PLACEHOLDER in fdt_region
    assert image[576:596] == bundle.android_id(image=image)[:20]


def test_recovery_dtb_checks_the_model() -> None:
    wrong = make_fdt(
        {"compatible": bundle.BOARD_IDENTITY["crumpet"][0], "model": b"Other\0"},
        {"chosen": {"bootargs": b"x\0"}},
    )
    with pytest.raises(FatalError, match="unexpected crumpet PVT model"):
        bundle.recovery_dtb(board="crumpet", kernel=kernel_with(wrong))


def test_recovery_dtb_rejects_an_unsupported_board() -> None:
    with pytest.raises(FatalError, match="unsupported board"):
        bundle.recovery_dtb(board="donut", kernel=kernel_with(board_fdt()))


def test_recovery_dtb_wants_exactly_one_pvt() -> None:
    foreign = make_fdt({"compatible": b"other\0", "model": b"m\0"}, {})
    with pytest.raises(FatalError, match="expected exactly one"):
        bundle.recovery_dtb(board="crumpet", kernel=kernel_with(foreign))
    fdt = board_fdt()
    stuffed = bytearray(kernel_with())
    stuffed[0x110000 : 0x110000 + len(fdt)] = fdt
    stuffed[0x118000 : 0x118000 + len(fdt)] = fdt
    with pytest.raises(FatalError, match="expected exactly one"):
        bundle.recovery_dtb(board="crumpet", kernel=bytes(stuffed))


def test_rounded_rounds_up_to_the_page() -> None:
    assert bundle.rounded(page=0x800, size=0x801) == 0x1000
    assert bundle.rounded(page=0x800, size=0x800) == 0x800
