from __future__ import annotations

import struct

import pytest

from firebreak.formats.mt8167 import firmware
from firebreak.formats.mt8167.bundle import fdt_properties
from firebreak.ui import FatalError

SAMPLE = [
    ("serial", b"ABCD0123EFGH4567", 1, 0o444),
    ("board_id", b"0180001400020018", 1, 0o444),
]


def make_idme(records: list[tuple[str, bytes, int, int]]) -> bytes:
    out = bytearray(firmware.IDME_MAGIC + struct.pack("<I", len(records)))
    for name, value, exported, permissions in records:
        out += name.encode("ascii").ljust(16, b"\0")
        out += struct.pack("<III", len(value), exported, permissions)
        out += value + bytes((-len(value)) % 4)
    return bytes(out)


def make_template() -> bytes:
    return struct.pack(">10I", 0xD00DFEED, 0, 56, 0, 40, 17, 16, 0, 0, 0) + bytes(16)


def test_idme_block_parses_records() -> None:
    records = firmware.idme_block(data=make_idme(SAMPLE))
    assert records["serial"]["value"] == b"ABCD0123EFGH4567"
    assert records["board_id"]["exported"] == 1
    assert records["serial"]["permissions"] == 0o444


def test_idme_block_rejects_a_bad_magic() -> None:
    with pytest.raises(FatalError, match="unknown or truncated"):
        firmware.idme_block(data=b"not-an-idme-container")


def test_idme_block_rejects_a_duplicate_name() -> None:
    twice = [("serial", b"AAAA", 1, 0o444), ("serial", b"BBBB", 1, 0o444)]
    with pytest.raises(FatalError, match="invalid IDME record"):
        firmware.idme_block(data=make_idme(twice))


def test_idme_block_rejects_a_truncated_record() -> None:
    with pytest.raises(FatalError, match="truncated IDME record"):
        firmware.idme_block(data=firmware.IDME_MAGIC + struct.pack("<I", 1) + b"short")


def test_idme_block_rejects_an_impossible_count() -> None:
    with pytest.raises(FatalError, match="count outside bound"):
        firmware.idme_block(data=firmware.IDME_MAGIC + struct.pack("<I", 0))


def test_idme_records_needs_a_container() -> None:
    with pytest.raises(FatalError, match="no IDME"):
        firmware.idme_records(data=bytes(firmware.IDME_PARTITION))


def test_idme_records_rejects_disagreeing_blocks() -> None:
    first, second = (
        make_idme(SAMPLE),
        make_idme([("serial", b"OTHER00000000000", 1, 0o444)]),
    )
    partition = bytearray(firmware.IDME_PARTITION)
    partition[: len(first)] = first
    partition[firmware.IDME_BLOCK : firmware.IDME_BLOCK + len(second)] = second
    with pytest.raises(FatalError, match="disagreeing containers"):
        firmware.idme_records(data=bytes(partition))


def test_idme_records_spans_the_partition() -> None:
    block = make_idme(SAMPLE)
    partition = bytearray(firmware.IDME_PARTITION)
    partition[: len(block)] = block
    partition[firmware.IDME_BLOCK : firmware.IDME_BLOCK + len(block)] = block
    assert (
        firmware.idme_records(data=bytes(partition))["serial"]["value"][:4] == b"ABCD"
    )


def test_mtd_partition_checks_geometry() -> None:
    table = 'mtd6: 00200000 00020000 "idme_nand"\n'
    with pytest.raises(FatalError, match="unexpected MTD"):
        firmware.mtd_partition(name="idme_nand", size=0x200000, table=table)


def test_mtd_partition_needs_one_match() -> None:
    with pytest.raises(FatalError, match="unexpected MTD"):
        firmware.mtd_partition(name="idme_nand", size=0x200000, table="")


def test_mtd_partition_resolves_a_node() -> None:
    table = (
        "dev: size erasesize name\n"
        'mtd0: 00040000 00040000 "brhgptpl_0"\n'
        'mtd6: 00200000 00040000 "idme_nand"\n'
    )
    assert firmware.mtd_partition(name="idme_nand", size=0x200000, table=table) == (
        "/dev/mtd/mtd6"
    )


def test_serialize_fdt_round_trips() -> None:
    nodes = {
        "/": {"compatible": b"amzn,crumpet-pvt\0"},
        "/chosen": {"atag,devinfo": b"\x01\x02\x03\x04", "bootargs": b"ro\0"},
        "/idme": {},
        "/idme/serial": {"permission": b"\x00\x00\x00\x04", "value": b"ABCD0123"},
    }
    result = firmware.serialize_fdt(nodes=nodes, template=make_template())
    assert fdt_properties(data=result) == nodes
