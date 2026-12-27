from __future__ import annotations

import struct
import zlib
from collections.abc import Callable

import pytest

from firebreak.formats.mt8167 import doebrite_gpt as gpt
from firebreak.ui import FatalError

GARBAGE = bytes(gpt.BOOT0_SIZE)

M64_BOOT_A = (gpt.BOOT_A_START_LBA, gpt.BOOT_A_64M_END_LBA)
M64_BOOT_B = (gpt.BOOT_B_START_LBA, gpt.BOOT_B_64M_END_LBA)
SHARED_BOOT_B = (gpt.BOOT_A_START_LBA, gpt.BOOT_A_64M_END_LBA)
STOCK_BOOT_A = (gpt.BOOT_A_START_LBA, gpt.BOOT_A_STOCK_END_LBA)
STOCK_BOOT_B = (gpt.BOOT_B_START_LBA, gpt.BOOT_B_STOCK_END_LBA)


def _build_boot0(
    *,
    disk_guid: bytes = b"\xd0" * 16,
    header_mutate: Callable[[bytearray], None] | None = None,
    partitions: dict[str, tuple[int, int]] | None = None,
) -> bytearray:
    full = _stock_partitions() if partitions is None else partitions
    entries = bytearray()
    for index, (name, (first, last)) in enumerate(full.items()):
        entries += _entry(
            first=first, last=last, name=name, part_guid=bytes([index + 1]) * 16
        )
    image = bytearray(gpt.BOOT0_SIZE)
    for offset in range(gpt.GPT_PRELOADER_OFF, gpt.BOOT0_SIZE):
        image[offset] = 0xA5
    image[gpt.GPT_ENTRIES_OFF : gpt.GPT_ENTRIES_OFF + len(entries)] = entries
    header = bytearray(gpt.GPT_HEADER_MIN)
    header[0:8] = gpt.GPT_SIGNATURE
    struct.pack_into("<I", header, gpt.GPT_REVISION_OFF, gpt.GPT_REVISION)
    struct.pack_into("<I", header, gpt.GPT_HEADER_SIZE_OFF, gpt.GPT_HEADER_MIN)
    header[gpt.GPT_DISK_GUID_OFF : gpt.GPT_DISK_GUID_OFF + gpt.GPT_GUID_SIZE] = (
        disk_guid
    )
    entries_lba = (gpt.GPT_ENTRIES_OFF - gpt.GPT_LBA_BASE) // gpt.GPT_LBA_BYTES
    struct.pack_into("<Q", header, gpt.GPT_ENTRIES_LBA_OFF, entries_lba)
    struct.pack_into("<I", header, gpt.GPT_ENTRY_COUNT_OFF, len(full))
    struct.pack_into("<I", header, gpt.GPT_ENTRY_STRIDE_OFF, gpt.GPT_ENTRY_STRIDE)
    struct.pack_into(
        "<I", header, gpt.GPT_ENTRIES_CRC_OFF, zlib.crc32(bytes(entries)) & gpt.MASK32
    )
    if header_mutate is not None:
        header_mutate(header)
    struct.pack_into("<I", header, gpt.GPT_HEADER_CRC_OFF, 0)
    struct.pack_into(
        "<I", header, gpt.GPT_HEADER_CRC_OFF, zlib.crc32(bytes(header)) & gpt.MASK32
    )
    image[gpt.GPT_HEADER_OFF : gpt.GPT_HEADER_OFF + len(header)] = header
    return image


def _entry(*, first: int, last: int, name: str, part_guid: bytes) -> bytes:
    record = bytearray(gpt.GPT_ENTRY_STRIDE)
    record[0 : gpt.GPT_GUID_SIZE] = bytes(range(1, 1 + gpt.GPT_GUID_SIZE))
    record[gpt.GPT_ENTRY_GUID_OFF : gpt.GPT_ENTRY_GUID_OFF + gpt.GPT_GUID_SIZE] = (
        part_guid
    )
    struct.pack_into("<QQ", record, gpt.GPT_ENTRY_RANGE_OFF, first, last)
    encoded = name.encode("utf-16le")
    record[gpt.GPT_ENTRY_NAME_OFF : gpt.GPT_ENTRY_NAME_OFF + len(encoded)] = encoded
    return bytes(record)


def _stock_partitions(
    *,
    boot_a: tuple[int, int] = STOCK_BOOT_A,
    boot_b: tuple[int, int] = STOCK_BOOT_B,
) -> dict[str, tuple[int, int]]:
    parts = dict(gpt.EXPECTED_PARTITIONS)
    parts[gpt.BOOT_A_PARTITION] = boot_a
    parts[gpt.BOOT_B_PARTITION] = boot_b
    return parts


def test_is_gpt_64m_false_on_garbage() -> None:
    assert gpt.is_gpt_64m(GARBAGE) is False


def test_is_gpt_64m_false_on_stock() -> None:
    assert gpt.is_gpt_64m(bytes(_build_boot0())) is False


def test_is_gpt_64m_true_after_patch() -> None:
    assert gpt.is_gpt_64m(gpt.patch_gpt_64m(bytes(_build_boot0()))) is True


def test_is_shared_gpt_detects_alias() -> None:
    shared = bytes(
        _build_boot0(
            partitions=_stock_partitions(boot_a=M64_BOOT_A, boot_b=SHARED_BOOT_B)
        )
    )
    assert gpt.is_shared_gpt(shared) is True
    assert gpt.is_gpt_64m(shared) is False


def test_is_shared_gpt_false_on_garbage() -> None:
    assert gpt.is_shared_gpt(GARBAGE) is False


def test_is_shared_gpt_false_on_stock() -> None:
    assert gpt.is_shared_gpt(bytes(_build_boot0())) is False


def test_parse_rejects_inverted_bounds() -> None:
    image = _build_boot0(partitions=_stock_partitions(boot_a=(0x5000, 0x1000)))
    with pytest.raises(FatalError, match="partition bounds"):
        gpt.validate_boot0(bytes(image))


def test_parse_rejects_oversized_range() -> None:
    image = _build_boot0(
        partitions=_stock_partitions(boot_a=(gpt.BOOT_A_START_LBA, 0x20001))
    )
    with pytest.raises(FatalError, match="partition range"):
        gpt.validate_boot0(bytes(image))


def test_patch_is_idempotent() -> None:
    once = gpt.patch_gpt_64m(bytes(_build_boot0()))
    assert gpt.patch_gpt_64m(once) == once


def test_patch_preserves_guids() -> None:
    image = bytes(_build_boot0())
    before = gpt.validate_boot0(image)
    after = gpt.validate_boot0(gpt.patch_gpt_64m(image))
    assert after.disk_guid == before.disk_guid
    assert after.guids == before.guids


def test_patch_preserves_header_area_and_preloader() -> None:
    image = bytes(_build_boot0())
    patched = gpt.patch_gpt_64m(image)
    assert patched[: gpt.GPT_RESERVED_END] == image[: gpt.GPT_RESERVED_END]
    assert patched[gpt.GPT_PRELOADER_OFF :] == image[gpt.GPT_PRELOADER_OFF :]
    assert len(patched) == gpt.BOOT0_SIZE


def test_patch_sets_64m_ranges() -> None:
    parsed = gpt.validate_boot0(gpt.patch_gpt_64m(bytes(_build_boot0())))
    assert parsed.partitions[gpt.BOOT_A_PARTITION] == M64_BOOT_A
    assert parsed.partitions[gpt.BOOT_B_PARTITION] == M64_BOOT_B


def test_validate_boot0_accepts_stock() -> None:
    parsed = gpt.validate_boot0(bytes(_build_boot0()))
    assert parsed.partitions[gpt.BOOT_A_PARTITION] == STOCK_BOOT_A
    assert parsed.partitions[gpt.BOOT_B_PARTITION] == STOCK_BOOT_B


def test_validate_rejects_bad_entry_crc() -> None:
    image = _build_boot0()
    image[gpt.GPT_ENTRIES_OFF] ^= 0xFF
    with pytest.raises(FatalError, match="entry array CRC32"):
        gpt.validate_boot0(bytes(image))


def test_validate_rejects_bad_entry_geometry() -> None:
    def mutate(header: bytearray) -> None:
        struct.pack_into("<I", header, gpt.GPT_ENTRY_STRIDE_OFF, 64)

    with pytest.raises(FatalError, match="entry geometry"):
        gpt.validate_boot0(bytes(_build_boot0(header_mutate=mutate)))


def test_validate_rejects_bad_header_crc() -> None:
    image = _build_boot0()
    image[gpt.GPT_HEADER_OFF + gpt.GPT_DISK_GUID_OFF] ^= 0xFF
    with pytest.raises(FatalError, match="header CRC32"):
        gpt.validate_boot0(bytes(image))


def test_validate_rejects_bad_header_size() -> None:
    def mutate(header: bytearray) -> None:
        struct.pack_into("<I", header, gpt.GPT_HEADER_SIZE_OFF, 8)

    with pytest.raises(FatalError, match="header size"):
        gpt.validate_boot0(bytes(_build_boot0(header_mutate=mutate)))


def test_validate_rejects_bad_revision() -> None:
    image = _build_boot0()
    struct.pack_into("<I", image, gpt.GPT_HEADER_OFF + gpt.GPT_REVISION_OFF, 0x20000)
    with pytest.raises(FatalError, match="revision"):
        gpt.validate_boot0(bytes(image))


def test_validate_rejects_bad_signature() -> None:
    image = _build_boot0()
    image[gpt.GPT_HEADER_OFF] ^= 0xFF
    with pytest.raises(FatalError, match="signature"):
        gpt.validate_boot0(bytes(image))


def test_validate_rejects_entries_outside_region() -> None:
    def mutate(header: bytearray) -> None:
        struct.pack_into("<Q", header, gpt.GPT_ENTRIES_LBA_OFF, 6)

    with pytest.raises(FatalError, match="outside"):
        gpt.validate_boot0(bytes(_build_boot0(header_mutate=mutate)))


def test_validate_rejects_mixed_layout() -> None:
    image = _build_boot0(
        partitions=_stock_partitions(boot_a=M64_BOOT_A, boot_b=STOCK_BOOT_B)
    )
    with pytest.raises(FatalError, match="mixed boot-slot"):
        gpt.validate_boot0(bytes(image))


def test_validate_rejects_unexpected_partition_set() -> None:
    partitions = _stock_partitions()
    del partitions["persist"]
    with pytest.raises(FatalError, match="partition set"):
        gpt.validate_boot0(bytes(_build_boot0(partitions=partitions)))


def test_validate_rejects_wrong_boot_a_end() -> None:
    image = _build_boot0(
        partitions=_stock_partitions(boot_a=(gpt.BOOT_A_START_LBA, 0x3333))
    )
    with pytest.raises(FatalError, match="boot_a end LBA"):
        gpt.validate_boot0(bytes(image))


def test_validate_rejects_wrong_boot_a_start() -> None:
    image = _build_boot0(
        partitions=_stock_partitions(
            boot_a=(gpt.BOOT_A_START_LBA + 1, gpt.BOOT_A_STOCK_END_LBA)
        )
    )
    with pytest.raises(FatalError, match="boot_a start LBA"):
        gpt.validate_boot0(bytes(image))


def test_validate_rejects_wrong_boot_b_end() -> None:
    image = _build_boot0(
        partitions=_stock_partitions(boot_b=(gpt.BOOT_B_START_LBA, 0x3000))
    )
    with pytest.raises(FatalError, match="boot_b end LBA"):
        gpt.validate_boot0(bytes(image))


def test_validate_rejects_wrong_boot_b_start() -> None:
    image = _build_boot0(
        partitions=_stock_partitions(boot_b=(0x1500, gpt.BOOT_B_STOCK_END_LBA))
    )
    with pytest.raises(FatalError, match="boot_b start LBA"):
        gpt.validate_boot0(bytes(image))


def test_validate_rejects_wrong_fixed_range() -> None:
    partitions = _stock_partitions()
    partitions["tee1"] = (0xE00, 0x1300)
    with pytest.raises(FatalError, match="unexpected GPT range"):
        gpt.validate_boot0(bytes(_build_boot0(partitions=partitions)))


def test_validate_rejects_wrong_size() -> None:
    with pytest.raises(FatalError, match="size"):
        gpt.validate_boot0(bytes(gpt.BOOT0_SIZE - 1))
