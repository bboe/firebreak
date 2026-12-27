from __future__ import annotations

import struct
import zlib
from typing import NamedTuple

from firebreak.ui import FatalError

BOOT0_SIZE = 0x40000
BOOT_A_64M_END_LBA = 0x52FF
BOOT_A_PARTITION = "boot_a"
BOOT_A_START_LBA = 0x1300
BOOT_A_STOCK_END_LBA = 0x223F
BOOT_B_64M_END_LBA = 0x673F
BOOT_B_PARTITION = "boot_b"
BOOT_B_START_LBA = 0x2740
BOOT_B_STOCK_END_LBA = 0x367F
BOOT_SLOT_NAMES = (BOOT_A_PARTITION, BOOT_B_PARTITION)
EXPECTED_PARTITIONS = {
    "brhgptpl_0": (0x0, 0x3F),
    "brhgptpl_1": (0x400, 0x43F),
    "brhgptpl_2": (0x800, 0x83F),
    "brhgptpl_3": (0xC00, 0xC3F),
    "idme_nand": (0x600, 0x7FF),
    "lk_a": (0x100, 0x27F),
    "lk_b": (0x280, 0x3FF),
    "misc": (0xA00, 0xBFF),
    "persist": (0x3680, 0x3E7F),
    "reserve0": (0x40, 0xFF),
    "reserve1": (0x440, 0x5FF),
    "reserve2": (0x840, 0x9FF),
    "reserve3": (0xC40, 0xDFF),
    "tee1": (0xE00, 0x12FF),
    "tee2": (0x2240, 0x273F),
    "userdata": (0x3E80, 0x1FDFF),
}
GPT_ATTRS_OFF = 0x30
GPT_DISK_GUID_OFF = 0x38
GPT_ENTRIES_CRC_OFF = 0x58
GPT_ENTRIES_LBA_OFF = 0x48
GPT_ENTRIES_OFF = 0x4000
GPT_ENTRY_COUNT_OFF = 0x50
GPT_ENTRY_GUID_OFF = 0x10
GPT_ENTRY_MAX = 128
GPT_ENTRY_NAME_OFF = 0x38
GPT_ENTRY_RANGE_OFF = 0x20
GPT_ENTRY_STRIDE = 128
GPT_ENTRY_STRIDE_OFF = 0x54
GPT_GUID_SIZE = 16
GPT_HEADER_CRC_OFF = 0x10
GPT_HEADER_MIN = 92
GPT_HEADER_OFF = 0x3000
GPT_HEADER_SIZE_MAX = 4096
GPT_HEADER_SIZE_OFF = 0x0C
GPT_LBA_BASE = 0x2000
GPT_LBA_BYTES = 0x1000
GPT_MAX_END = 0x8000
GPT_PRELOADER_OFF = 0x8000
GPT_RESERVED_END = 0x2000
GPT_REVISION = 0x10000
GPT_REVISION_OFF = 0x08
GPT_SIGNATURE = b"EFI PART"
MASK32 = 0xFFFFFFFF
PARTITION_LBA_LIMIT = 0x20000


class _Gpt(NamedTuple):
    disk_guid: bytes
    entries_size: int
    entries_start: int
    guids: frozenset[bytes]
    header_size: int
    partitions: dict[str, tuple[int, int]]


def _parse_entries(
    *, count: int, entries: bytes, stride: int
) -> tuple[dict[str, tuple[int, int]], set[bytes]]:
    partitions: dict[str, tuple[int, int]] = {}
    guids: set[bytes] = set()
    for index in range(count):
        record = entries[index * stride : (index + 1) * stride]
        if record[:GPT_GUID_SIZE] == bytes(GPT_GUID_SIZE):
            continue
        first, last = struct.unpack_from("<QQ", record, GPT_ENTRY_RANGE_OFF)
        if first > last:
            raise FatalError(message="invalid GPT partition bounds")
        name = record[GPT_ENTRY_NAME_OFF:stride].decode("utf-16le").split("\0", 1)[0]
        if not name or name in partitions:
            raise FatalError(message="duplicate or empty GPT partition name")
        if last >= PARTITION_LBA_LIMIT:
            raise FatalError(message="unexpected GPT partition range")
        partitions[name] = (first, last)
        guids.add(record[GPT_ENTRY_GUID_OFF : GPT_ENTRY_GUID_OFF + GPT_GUID_SIZE])
    return partitions, guids


def _parse_gpt(image: bytes) -> _Gpt:
    if len(image) != BOOT0_SIZE:
        raise FatalError(message="unexpected brhgptpl_0 size")
    header = image[GPT_HEADER_OFF : GPT_HEADER_OFF + GPT_HEADER_MIN]
    if header[:8] != GPT_SIGNATURE:
        raise FatalError(message="GPT header signature missing")
    if struct.unpack_from("<I", header, GPT_REVISION_OFF)[0] != GPT_REVISION:
        raise FatalError(message="unsupported GPT revision")
    header_size = struct.unpack_from("<I", header, GPT_HEADER_SIZE_OFF)[0]
    if not GPT_HEADER_MIN <= header_size <= GPT_HEADER_SIZE_MAX or (
        GPT_HEADER_OFF + header_size > GPT_MAX_END
    ):
        raise FatalError(message="invalid GPT header size")
    stored_crc = struct.unpack_from("<I", header, GPT_HEADER_CRC_OFF)[0]
    check = bytearray(image[GPT_HEADER_OFF : GPT_HEADER_OFF + header_size])
    struct.pack_into("<I", check, GPT_HEADER_CRC_OFF, 0)
    if zlib.crc32(check) & MASK32 != stored_crc:
        raise FatalError(message="invalid GPT header CRC32")
    entries_lba, count, stride, entries_crc = struct.unpack_from(
        "<QIII", header, GPT_ENTRIES_LBA_OFF
    )
    entries_start = GPT_LBA_BASE + entries_lba * GPT_LBA_BYTES
    entries_end = entries_start + count * stride
    if stride != GPT_ENTRY_STRIDE or not 0 < count <= GPT_ENTRY_MAX:
        raise FatalError(message="invalid GPT entry geometry")
    if not GPT_ENTRIES_OFF <= entries_start < entries_end <= GPT_MAX_END:
        raise FatalError(message="GPT entry array outside brhgptpl_0 header region")
    entries = image[entries_start:entries_end]
    if zlib.crc32(entries) & MASK32 != entries_crc:
        raise FatalError(message="invalid GPT entry array CRC32")
    partitions, guids = _parse_entries(count=count, entries=entries, stride=stride)
    return _Gpt(
        disk_guid=image[
            GPT_HEADER_OFF + GPT_DISK_GUID_OFF : GPT_HEADER_OFF
            + GPT_DISK_GUID_OFF
            + GPT_GUID_SIZE
        ],
        entries_size=count * stride,
        entries_start=entries_start,
        guids=frozenset(guids),
        header_size=header_size,
        partitions=partitions,
    )


def _verify_patch(*, gpt: _Gpt, image: bytes, result: bytes) -> None:
    if result[:GPT_RESERVED_END] != image[:GPT_RESERVED_END]:
        raise FatalError(message="GPT patch changed boot0 header area")
    if result[GPT_PRELOADER_OFF:] != image[GPT_PRELOADER_OFF:]:
        raise FatalError(message="GPT patch changed stock preloader")
    patched = validate_boot0(result)
    if patched.disk_guid != gpt.disk_guid:
        raise FatalError(message="GPT patch changed disk GUID")
    if patched.guids != gpt.guids:
        raise FatalError(message="GPT patch changed partition GUIDs")
    if not is_gpt_64m(result):
        raise FatalError(message="boot-slot GPT verification failed")


def is_gpt_64m(image: bytes) -> bool:
    try:
        gpt = validate_boot0(image)
    except FatalError:
        return False
    return gpt.partitions[BOOT_A_PARTITION] == (
        BOOT_A_START_LBA,
        BOOT_A_64M_END_LBA,
    ) and gpt.partitions[BOOT_B_PARTITION] == (BOOT_B_START_LBA, BOOT_B_64M_END_LBA)


def is_shared_gpt(image: bytes) -> bool:
    try:
        gpt = validate_boot0(image)
    except FatalError:
        return False
    return gpt.partitions[BOOT_B_PARTITION] == (BOOT_A_START_LBA, BOOT_A_64M_END_LBA)


def patch_gpt_64m(image: bytes) -> bytes:
    gpt = validate_boot0(image)
    out = bytearray(image)
    targets = {
        BOOT_A_PARTITION: (BOOT_A_START_LBA, BOOT_A_64M_END_LBA),
        BOOT_B_PARTITION: (BOOT_B_START_LBA, BOOT_B_64M_END_LBA),
    }
    seen: set[str] = set()
    for index in range(gpt.entries_size // GPT_ENTRY_STRIDE):
        offset = gpt.entries_start + index * GPT_ENTRY_STRIDE
        record = out[offset : offset + GPT_ENTRY_STRIDE]
        if record[:GPT_GUID_SIZE] == bytes(GPT_GUID_SIZE):
            continue
        name = record[GPT_ENTRY_NAME_OFF:GPT_ENTRY_STRIDE].decode("utf-16le")
        name = name.split("\0", 1)[0]
        if name in targets:
            struct.pack_into("<QQ", out, offset + GPT_ENTRY_RANGE_OFF, *targets[name])
            seen.add(name)
    if seen != set(targets):
        raise FatalError(message="boot slot partition missing from GPT")
    entries = out[gpt.entries_start : gpt.entries_start + gpt.entries_size]
    struct.pack_into(
        "<I", out, GPT_HEADER_OFF + GPT_ENTRIES_CRC_OFF, zlib.crc32(entries) & MASK32
    )
    struct.pack_into("<I", out, GPT_HEADER_OFF + GPT_HEADER_CRC_OFF, 0)
    struct.pack_into(
        "<I",
        out,
        GPT_HEADER_OFF + GPT_HEADER_CRC_OFF,
        zlib.crc32(out[GPT_HEADER_OFF : GPT_HEADER_OFF + gpt.header_size]) & MASK32,
    )
    result = bytes(out)
    _verify_patch(gpt=gpt, image=image, result=result)
    return result


def validate_boot0(image: bytes) -> _Gpt:
    gpt = _parse_gpt(image)
    partitions = gpt.partitions
    if set(partitions) != set(EXPECTED_PARTITIONS) | set(BOOT_SLOT_NAMES):
        raise FatalError(message="unexpected doebrite GPT partition set")
    for name, bounds in EXPECTED_PARTITIONS.items():
        if partitions.get(name) != bounds:
            raise FatalError(message=f"unexpected GPT range: {name}")
    a_start, a_end = partitions[BOOT_A_PARTITION]
    b_start, b_end = partitions[BOOT_B_PARTITION]
    shared = (b_start, b_end) == (BOOT_A_START_LBA, BOOT_A_64M_END_LBA)
    if a_start != BOOT_A_START_LBA:
        raise FatalError(message="unexpected boot_a start LBA")
    if a_end not in {BOOT_A_STOCK_END_LBA, BOOT_A_64M_END_LBA}:
        raise FatalError(message="unexpected boot_a end LBA")
    if b_start != BOOT_B_START_LBA and not shared:
        raise FatalError(message="unexpected boot_b start LBA")
    if b_end not in {BOOT_B_STOCK_END_LBA, BOOT_B_64M_END_LBA} and not shared:
        raise FatalError(message="unexpected boot_b end LBA")
    stock_pair = (a_end == BOOT_A_STOCK_END_LBA) == (b_end == BOOT_B_STOCK_END_LBA)
    if not stock_pair and not shared:
        raise FatalError(message="mixed boot-slot GPT layout")
    return gpt
