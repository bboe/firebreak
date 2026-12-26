from __future__ import annotations

import struct
from typing import TYPE_CHECKING

import pytest

from firebreak.formats.mt8167.firmware import serialize_fdt
from firebreak.reach import mt8167_data as data
from firebreak.ui import FatalError

if TYPE_CHECKING:
    import pathlib

BOARD_ID = b"0180001400020018"
PERMISSION = struct.pack(">I", 0o444)
SERIAL = b"ABCD0123EFGH4567"


def capture_fdt(*, devinfo: bytes, idme_nodes: dict[str, dict[str, bytes]]) -> bytes:
    nodes = {"/": {}, "/chosen": {"atag,devinfo": devinfo}, "/idme": {}, **idme_nodes}
    return serialize_fdt(nodes=nodes, template=make_template())


def make_capture(
    *, devinfo: bytes | None = None, idme_nodes: dict | None = None
) -> bytes:
    devinfo = make_devinfo() if devinfo is None else devinfo
    if idme_nodes is None:
        idme_nodes = {
            "/idme/board_id": {"permission": PERMISSION, "value": BOARD_ID},
            "/idme/serial": {"permission": PERMISSION, "value": SERIAL},
        }
    fdt = capture_fdt(devinfo=devinfo, idme_nodes=idme_nodes)
    body = data.CAPTURE_MAGIC + devinfo + struct.pack("<I", len(fdt)) + fdt
    return body.ljust(data.CAPTURE_SIZE, b"\0")


def make_devinfo(*, rollback: tuple[int, int] = (1, 0)) -> bytes:
    words = [0] * data.DEVINFO_WORDS
    words[0] = 100
    words[54], words[55] = rollback
    return struct.pack(f"<{data.DEVINFO_WORDS}I", *words)


def make_idme(records: list[tuple[str, bytes, int, int]]) -> bytes:
    block = bytearray(b"beefdeed2.1\0" + struct.pack("<I", len(records)))
    for name, value, exported, permissions in records:
        block += name.encode("ascii").ljust(16, b"\0")
        block += struct.pack("<III", len(value), exported, permissions)
        block += value + bytes((-len(value)) % 4)
    partition = bytearray(data.IDME_PARTITION)
    partition[: len(block)] = block
    return bytes(partition)


STOCK_IDME = make_idme([("serial", SERIAL, 1, 0o444), ("board_id", BOARD_ID, 1, 0o444)])


def make_template() -> bytes:
    return struct.pack(">10I", 0xD00DFEED, 0, 56, 0, 40, 17, 16, 0, 0, 0) + bytes(16)


def test_collect_reads_and_writes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    capture = make_capture()
    recovery = serialize_fdt(
        nodes={
            "/": {"compatible": b"amzn,crumpet-pvt\0"},
            "/chosen": {
                "atag,devinfo": make_devinfo(),
                "echomuse,lk-device-data": capture,
            },
        },
        template=make_template(),
    )
    reads = {"/dev/mtd/mtd6": STOCK_IDME, "/sys/firmware/fdt": recovery}
    monkeypatch.setattr(name="recovery_gate", target=data, value=lambda: None)
    monkeypatch.setattr(
        name="mtd_table",
        target=data,
        value=lambda: 'mtd6: 00200000 00040000 "idme_nand"\n',
    )
    monkeypatch.setattr(
        name="read_binary", target=data, value=lambda *, source: reads[source]
    )
    result = data.collect(work=tmp_path)
    assert result.board_compatible == b"amzn,crumpet-pvt"
    assert (tmp_path / "idme.bin").read_bytes() == STOCK_IDME
    assert (tmp_path / "stock-lk.dtb").exists()


def test_collect_rejects_a_wrong_board_tree(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    recovery = serialize_fdt(
        nodes={"/": {"compatible": b"amzn,donut\0"}, "/chosen": {}},
        template=make_template(),
    )
    reads = {"/sys/firmware/fdt": recovery}
    monkeypatch.setattr(name="recovery_gate", target=data, value=lambda: None)
    monkeypatch.setattr(
        name="read_binary", target=data, value=lambda *, source: reads[source]
    )
    with pytest.raises(FatalError, match="not a crumpet PVT"):
        data.collect(work=tmp_path)


def test_parse_capture_rejects_a_bad_magic() -> None:
    with pytest.raises(FatalError, match="missing the original-LK"):
        data.parse_capture(data=bytes(data.CAPTURE_SIZE))


def test_parse_capture_rejects_a_short_devinfo() -> None:
    broken = bytearray(make_capture())
    struct.pack_into("<I", broken, 8, 0)
    with pytest.raises(FatalError, match="invalid devinfo"):
        data.parse_capture(data=bytes(broken))


def test_recovery_gate_rejects_the_wrong_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        name="run",
        target=data,
        value=lambda **_: type("R", (), {"stdout": "sideload\n"})(),
    )
    with pytest.raises(FatalError, match="qualified Echo MT8167 RAM recovery"):
        data.recovery_gate()


def test_read_nand_returns_exact_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = b"\xaa" * 0x40000 + b"\x00" * 16
    monkeypatch.setattr(
        name="command",
        target=data,
        value=lambda **_: type("R", (), {"stdout": payload})(),
    )
    result = data.read_nand(node="/dev/mtd/mtd0", size=0x40000)
    assert len(result) == 0x40000
    assert result == payload[: 0x40000]


def test_read_nand_rejects_short_data(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        name="command",
        target=data,
        value=lambda **_: type("R", (), {"stdout": b"\x00" * 100})(),
    )
    with pytest.raises(FatalError, match="NAND read returned 100 bytes"):
        data.read_nand(node="/dev/mtd/mtd0", size=0x40000)


def test_validate_accepts_a_matched_capture() -> None:
    result = data.validate(capture=make_capture(), idme=STOCK_IDME)
    assert result.serial == "ABCD0123EFGH4567"
    assert result.board_compatible == b"amzn,crumpet-pvt"
    assert result.meid is None


def test_validate_needs_an_exported_board_id() -> None:
    idme = make_idme([("serial", SERIAL, 1, 0o444), ("other", b"x", 1, 0o444)])
    with pytest.raises(FatalError, match="exported factory board_id"):
        data.validate(capture=make_capture(), idme=idme)


def test_validate_rejects_a_bad_rollback_profile() -> None:
    with pytest.raises(FatalError, match="rollback profile"):
        data.validate(
            capture=make_capture(devinfo=make_devinfo(rollback=(0, 0))), idme=STOCK_IDME
        )


def test_validate_rejects_a_bad_serial() -> None:
    idme = make_idme([("serial", b"!!", 1, 0o444), ("board_id", BOARD_ID, 1, 0o444)])
    with pytest.raises(FatalError, match="invalid factory serial"):
        data.validate(capture=make_capture(), idme=idme)


def test_validate_rejects_a_wrong_idme_length() -> None:
    with pytest.raises(FatalError, match="unexpected IDME partition length"):
        data.validate(capture=make_capture(), idme=b"short")


def test_validate_rejects_an_incomplete_export() -> None:
    idme = make_idme([
        ("serial", SERIAL, 1, 0o444),
        ("board_id", BOARD_ID, 1, 0o444),
        ("extra", b"zz", 1, 0o444),
    ])
    with pytest.raises(FatalError, match="incomplete original LK IDME export"):
        data.validate(capture=make_capture(), idme=idme)


def test_validate_rejects_an_unsupported_selector() -> None:
    idme = make_idme([
        ("serial", SERIAL, 1, 0o444),
        ("board_id", b"ffffff0000000000", 1, 0o444),
    ])
    nodes = {
        "/idme/board_id": {"permission": PERMISSION, "value": b"ffffff0000000000"},
        "/idme/serial": {"permission": PERMISSION, "value": SERIAL},
    }
    with pytest.raises(FatalError, match="unsupported factory board selector"):
        data.validate(capture=make_capture(idme_nodes=nodes), idme=idme)


def test_validate_rejects_disagreeing_idme() -> None:
    nodes = {
        "/idme/board_id": {"permission": PERMISSION, "value": BOARD_ID},
        "/idme/serial": {"permission": PERMISSION, "value": b"WRONG9999WRONG99"},
    }
    with pytest.raises(FatalError, match="stock-LK and MTD IDME disagree"):
        data.validate(capture=make_capture(idme_nodes=nodes), idme=STOCK_IDME)
