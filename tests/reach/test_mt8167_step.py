from __future__ import annotations

import hashlib
import io
import json
import struct
import zipfile
from typing import TYPE_CHECKING

import pytest

from firebreak.devices import crumpet, doebrite
from firebreak.formats.mt8167 import ota as ota_mod
from firebreak.reach import mt8167_step
from firebreak.reach.mt8167_data import DeviceData
from firebreak.ui import FatalError

if TYPE_CHECKING:
    import pathlib

FAKE_KERNEL = b"\x00" * 1024
FAKE_RAMDISK = b"\x1f\x8b\x08" + b"\x00" * 1021
FAKE_TEE1 = (b"\x00" * 0x500000, {"full_tee1_sha256": "a" * 64})


STOCK = {
    "lk_build_desc": "6f7225e-20230406_233331",
    "product": "DOEBRITE",
    "unlock_status": "false",
}


STOCK_CRUMPET = {
    "lk_build_desc": "6f7225e-20230407_002912",
    "product": "CRUMPET",
    "unlock_status": "false",
}


class FakeFastboot:
    def __init__(self) -> None:
        self.did: list[str] = []

    def close(self) -> None:
        self.did.append("close")

    def hand_off(self, **_: object) -> list[str]:
        self.did.append("hand_off")
        return []


def _arm_expand(
    *,
    monkeypatch: pytest.MonkeyPatch,
    sixtyfour: bool,
    status: list[str],
) -> dict[str, object]:
    captured: dict[str, object] = {"commands": [], "verified": None, "written": None}
    boot0 = b"\x7f" * mt8167_step.BOOT0_SIZE

    def fake_adb_shell(*, command: str, timeout: float = 300) -> str:  # ruff: ignore[unused-function-argument]
        captured["commands"].append(command)
        if "bcb-status" in command:
            return status.pop(0)
        return ""

    monkeypatch.setattr(mt8167_step, "say", lambda **_: None)
    monkeypatch.setattr(mt8167_step, "adb_shell", fake_adb_shell)
    monkeypatch.setattr(mt8167_step, "mtd_table", lambda: "table")
    monkeypatch.setattr(mt8167_step, "mtd_partition", lambda **_: "/dev/mtd0")
    monkeypatch.setattr(mt8167_step, "read_nand", lambda **_: boot0)
    monkeypatch.setattr(mt8167_step, "save_backup", lambda **_: None)
    monkeypatch.setattr(mt8167_step, "is_gpt_64m", lambda _: sixtyfour)
    monkeypatch.setattr(
        mt8167_step, "patch_gpt_64m", lambda _: b"\xee" * mt8167_step.BOOT0_SIZE
    )
    monkeypatch.setattr(mt8167_step, "flush_caches", lambda: None)

    def fake_write(*, data: bytes, **_: object) -> None:
        captured["written"] = data

    def fake_verify(*, size: int, **_: object) -> None:
        captured["verified"] = size

    monkeypatch.setattr(mt8167_step, "nand_write_blocks", fake_write)
    monkeypatch.setattr(mt8167_step, "verify_full", fake_verify)
    return captured


def _crau_manifest(block_size: int, partitions: list[bytes]) -> bytes:
    out = _proto_field(
        ota_mod.MANIFEST_FIELD_BLOCK_SIZE, ota_mod.WIRE_VARINT, block_size
    )
    for p in partitions:
        out += _proto_field(ota_mod.MANIFEST_FIELD_PARTITION, ota_mod.WIRE_LENGTH, p)
    return out


def _donor_ota(
    *,
    preloader: bytes,
    tee1: bytes,
) -> bytes:
    bs = 512
    p_blocks = (len(preloader) + bs - 1) // bs
    t_blocks = (len(tee1) + bs - 1) // bs
    p_pad = preloader.ljust(p_blocks * bs, b"\x00")
    t_pad = tee1.ljust(t_blocks * bs, b"\x00")
    boot = make_boot_img(kernel=b"\xee" * 64)
    b_blocks = (len(boot) + bs - 1) // bs
    b_pad = boot.ljust(b_blocks * bs, b"\x00")
    p_op = _op(ota_mod.OP_REPLACE, 0, len(p_pad), [(0, p_blocks)])
    t_op = _op(ota_mod.OP_REPLACE, len(p_pad), len(t_pad), [(0, t_blocks)])
    b_op = _op(ota_mod.OP_REPLACE, len(p_pad) + len(t_pad), len(b_pad), [(0, b_blocks)])
    return _make_crau_ota(
        bs,
        [
            _partition("brhgptpl_0", len(p_pad), [p_op]),
            _partition("tee1", len(t_pad), [t_op]),
            _partition("boot", len(b_pad), [b_op]),
        ],
        p_pad + t_pad + b_pad,
    )


def _extent(start_block: int, num_blocks: int) -> bytes:
    return _proto_field(1, ota_mod.WIRE_VARINT, start_block) + _proto_field(
        2, ota_mod.WIRE_VARINT, num_blocks
    )


def _make_crau_ota(
    block_size: int,
    partitions: list[bytes],
    blob: bytes,
) -> bytes:
    manifest = _crau_manifest(block_size, partitions)
    header = (
        ota_mod.CRAU_MAGIC
        + struct.pack(">Q", ota_mod.CRAU_VERSION)
        + struct.pack(">Q", len(manifest))
        + struct.pack(">I", 0)
    )
    crau = header + manifest + blob
    fn = b"payload.bin"
    zip_hdr = struct.pack(
        "<IHHHHHIIIHH", 0x04034B50, 20, 0, 0, 0, 0, 0, len(crau), len(crau), len(fn), 0
    )
    return zip_hdr + fn + crau


def _op(
    op_type: int, data_offset: int, data_length: int, extents: list[tuple[int, int]]
) -> bytes:
    out = _proto_field(ota_mod.OP_FIELD_TYPE, ota_mod.WIRE_VARINT, op_type)
    out += _proto_field(ota_mod.OP_FIELD_DATA_OFFSET, ota_mod.WIRE_VARINT, data_offset)
    out += _proto_field(ota_mod.OP_FIELD_DATA_LENGTH, ota_mod.WIRE_VARINT, data_length)
    for s, n in extents:
        ext = _extent(s, n)
        out += _proto_field(ota_mod.OP_FIELD_DST_EXTENTS, ota_mod.WIRE_LENGTH, ext)
    return out


def _partition(name: str, new_size: int, ops: list[bytes]) -> bytes:
    out = _proto_field(ota_mod.PART_FIELD_NAME, ota_mod.WIRE_LENGTH, name.encode())
    new_info = _proto_field(ota_mod.PART_FIELD_NAME, ota_mod.WIRE_VARINT, new_size)
    out += _proto_field(ota_mod.PART_FIELD_NEW_INFO, ota_mod.WIRE_LENGTH, new_info)
    for o in ops:
        out += _proto_field(ota_mod.PART_FIELD_OPS, ota_mod.WIRE_LENGTH, o)
    return out


def _proto_field(field_no: int, wire: int, value: object) -> bytes:
    tag = _varint((field_no << 3) | wire)
    if wire == ota_mod.WIRE_VARINT:
        return tag + _varint(int(value))
    if wire == ota_mod.WIRE_LENGTH:
        data = value if isinstance(value, bytes) else bytes(value)
        return tag + _varint(len(data)) + data
    raise ValueError(wire)


def _raise_mismatch(**_: object) -> None:
    raise FatalError(message="read-back mismatch: got bad, expected good")


def _varint(value: int) -> bytes:
    out = bytearray()
    while value > 0x7F:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def arm(
    *, fastboot: bool = True, monkeypatch: pytest.MonkeyPatch, values: dict[str, str]
) -> None:
    monkeypatch.setattr(name="in_fastboot", target=mt8167_step, value=lambda: fastboot)
    monkeypatch.setattr(
        name="getvar", target=mt8167_step, value=lambda *, name: values[name]
    )


def arm_enabled(
    *,
    monkeypatch: pytest.MonkeyPatch,
    values: dict[str, str],
) -> FakeFastboot:
    arm(monkeypatch=monkeypatch, values=values)
    monkeypatch.setattr(mt8167_step, "ENABLED", True)
    monkeypatch.setattr(mt8167_step, "say", lambda **_: None)
    monkeypatch.setattr(mt8167_step, "stage_recovery", lambda **_: None)
    monkeypatch.setattr(mt8167_step, "ensure_bootchain", lambda **_: None)
    monkeypatch.setattr(mt8167_step, "power_off", lambda: None)
    return FakeFastboot()


def make_boot_img(*, kernel: bytes, page: int = 2048) -> bytes:
    mtk_header = bytearray(mt8167_step.MTK_HEADER)
    mtk_header[:4] = mt8167_step.MTK_MAGIC
    struct.pack_into("<I", mtk_header, 4, len(kernel))
    kernel_size = len(kernel) + mt8167_step.MTK_HEADER
    image = bytearray(page + kernel_size + page)
    image[:8] = b"ANDROID!"
    struct.pack_into("<I", image, 8, kernel_size)
    struct.pack_into("<I", image, 36, page)
    image[page : page + mt8167_step.MTK_HEADER] = mtk_header
    image[page + mt8167_step.MTK_HEADER : page + kernel_size] = kernel
    return bytes(image)


def make_ota_zip(*, boot_img: bytes, tmp_path: pathlib.Path) -> pathlib.Path:
    path = tmp_path / "donor.bin"
    bs = 4096
    boot_blocks = (len(boot_img) + bs - 1) // bs
    boot_padded = boot_blocks * bs
    blob = boot_img.ljust(boot_padded, b"\x00")
    op = _op(ota_mod.OP_REPLACE, 0, len(blob), [(0, boot_blocks)])
    part = _partition("boot", boot_padded, [op])
    data = _make_crau_ota(bs, [part], blob)
    path.write_bytes(data)
    return path


def test_a_device_not_in_fastboot_is_refused(
    *, monkeypatch: pytest.MonkeyPatch
) -> None:
    arm(fastboot=False, monkeypatch=monkeypatch, values=STOCK)
    with pytest.raises(FatalError, match="not in fastboot"):
        mt8167_step.gate(unlock=doebrite.ECHO_MT8167_V1_0_3)


def test_a_doebrite_second_pass_is_also_gated(
    *, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    arm(monkeypatch=monkeypatch, values=STOCK)
    with pytest.raises(FatalError, match="not enabled in this build"):
        mt8167_step.mt8167_step(
            phase=1, source=tmp_path, unlock=doebrite.ECHO_MT8167_V1_0_3
        )


def test_a_stock_crumpet_is_recognised_and_credits_devily(
    *, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    arm(monkeypatch=monkeypatch, values=STOCK_CRUMPET)
    with pytest.raises(FatalError, match="Devily0204"):
        mt8167_step.mt8167_step(
            phase=0, source=tmp_path, unlock=crumpet.ECHO_MT8167_V1_0_3
        )


def test_a_stock_doebrite_passes_the_gate_but_the_write_is_not_enabled(
    *, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    arm(monkeypatch=monkeypatch, values=STOCK)
    with pytest.raises(FatalError, match="not enabled in this build"):
        mt8167_step.mt8167_step(
            phase=0, source=tmp_path, unlock=doebrite.ECHO_MT8167_V1_0_3
        )


def test_activate_slot_crumpet(*, monkeypatch: pytest.MonkeyPatch) -> None:
    commands: list[str] = []

    def fake_adb_shell(*, command: str, timeout: float = 300) -> str:  # ruff: ignore[unused-function-argument]
        commands.append(command)
        if command == mt8167_step.ACTIVE_SLOT_SCRIPT:
            return "b"
        return ""

    monkeypatch.setattr(mt8167_step, "adb_shell", fake_adb_shell)
    monkeypatch.setattr(mt8167_step, "say", lambda **_: None)
    monkeypatch.setattr(
        mt8167_step,
        "mtd_table",
        lambda: 'mtd0: 00200000 00040000 "misc"',
    )
    monkeypatch.setattr(mt8167_step, "mtd_partition", lambda **_: "/dev/mtd0")
    mt8167_step.activate_slot(device_name="crumpet", slot="b")
    assert any("bcb-activate" in c for c in commands)
    assert not any("bcb-success" in c for c in commands)
    assert commands[-1] == mt8167_step.ACTIVE_SLOT_SCRIPT


def test_activate_slot_doebrite_fails_without_success_bits(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_adb_shell(*, command: str, timeout: float = 300) -> str:  # ruff: ignore[unused-function-argument]
        if "bcb-status" in command:
            return "slot_a=41 slot_b=41"
        return ""

    monkeypatch.setattr(mt8167_step, "adb_shell", fake_adb_shell)
    monkeypatch.setattr(mt8167_step, "say", lambda **_: None)
    monkeypatch.setattr(
        mt8167_step,
        "mtd_table",
        lambda: 'mtd0: 00200000 00040000 "misc"',
    )
    monkeypatch.setattr(mt8167_step, "mtd_partition", lambda **_: "/dev/mtd0")
    with pytest.raises(FatalError, match="success bits not set"):
        mt8167_step.activate_slot(device_name="doebrite", slot="a")


def test_activate_slot_doebrite_marks_success(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    commands: list[str] = []

    def fake_adb_shell(*, command: str, timeout: float = 300) -> str:  # ruff: ignore[unused-function-argument]
        commands.append(command)
        if "bcb-status" in command:
            return "slot_a=C1 slot_b=C1"
        if command == mt8167_step.ACTIVE_SLOT_SCRIPT:
            return "a"
        return ""

    monkeypatch.setattr(mt8167_step, "adb_shell", fake_adb_shell)
    monkeypatch.setattr(mt8167_step, "say", lambda **_: None)
    monkeypatch.setattr(
        mt8167_step,
        "mtd_table",
        lambda: 'mtd0: 00200000 00040000 "misc"',
    )
    monkeypatch.setattr(mt8167_step, "mtd_partition", lambda **_: "/dev/mtd0")
    mt8167_step.activate_slot(device_name="doebrite", slot="a")
    success_cmds = [c for c in commands if "bcb-success" in c]
    assert len(success_cmds) == 2
    assert any("bcb-status" in c for c in commands)


def test_activate_slot_fails_on_mismatch(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mt8167_step, "adb_shell", lambda **_: "a")
    monkeypatch.setattr(mt8167_step, "say", lambda **_: None)
    monkeypatch.setattr(
        mt8167_step,
        "mtd_table",
        lambda: 'mtd0: 00200000 00040000 "misc"',
    )
    monkeypatch.setattr(mt8167_step, "mtd_partition", lambda **_: "/dev/mtd0")
    with pytest.raises(FatalError, match="slot activation failed"):
        mt8167_step.activate_slot(device_name="crumpet", slot="b")


def test_activate_slot_rejects_invalid_slot(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mt8167_step, "say", lambda **_: None)
    with pytest.raises(FatalError, match="invalid target slot"):
        mt8167_step.activate_slot(device_name="crumpet", slot="c")


def test_an_already_unlocked_device_is_refused(
    *, monkeypatch: pytest.MonkeyPatch
) -> None:
    arm(monkeypatch=monkeypatch, values={**STOCK, "unlock_status": "true"})
    with pytest.raises(FatalError, match="locked bootloader"):
        mt8167_step.gate(unlock=doebrite.ECHO_MT8167_V1_0_3)


def test_build_tee1_falls_back_to_dummy_meid(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[dict[str, object]] = []

    def fake_candidate(**kwargs: object) -> tuple[bytes, dict[str, str]]:
        captured.append(kwargs)
        return (b"\x00" * 0x500000, {"full_tee1_sha256": "c" * 64})

    monkeypatch.setattr(
        mt8167_step,
        "oem_code_from_boot0",
        lambda **_: b"\x00" * 1024,
    )
    monkeypatch.setattr(mt8167_step, "firmware_bridge", lambda **_: b"\x00" * 4128)
    monkeypatch.setattr(
        mt8167_step, "firmware_dtb", lambda **_: (b"\x00" * 0x2000, 0x104)
    )
    monkeypatch.setattr(mt8167_step, "tee1_candidate", fake_candidate)
    data = DeviceData(
        board_compatible=b"amzn,crumpet-pvt",
        devinfo=b"\x00" * 404,
        idme=b"\x00" * 0x200000,
        meid=None,
        reference_fdt=b"\x00" * 64,
        serial="ABCD0123EFGH4567",
    )
    mt8167_step.build_tee1(
        boot0=b"\x00" * 0x40000,
        data=data,
        donor_atf=b"\x00" * 1024,
        donor_preloader=b"\x00" * 1024,
        stock_dtb=b"\x00" * 64,
        tee1_backup=b"\x00" * 0x500000,
    )
    assert captured[0]["config"]["meid"] == mt8167_step.DUMMY_MEID


def test_build_tee1_uses_device_meid_when_present(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_meid = b"RealMEIDValue16!"
    captured: list[dict[str, object]] = []

    def fake_candidate(**kwargs: object) -> tuple[bytes, dict[str, str]]:
        captured.append(kwargs)
        return (b"\x00" * 0x500000, {"full_tee1_sha256": "b" * 64})

    monkeypatch.setattr(
        mt8167_step,
        "oem_code_from_boot0",
        lambda **_: b"\x00" * 1024,
    )
    monkeypatch.setattr(mt8167_step, "firmware_bridge", lambda **_: b"\x00" * 4128)
    monkeypatch.setattr(
        mt8167_step, "firmware_dtb", lambda **_: (b"\x00" * 0x2000, 0x104)
    )
    monkeypatch.setattr(mt8167_step, "tee1_candidate", fake_candidate)
    data = DeviceData(
        board_compatible=b"amzn,crumpet-pvt",
        devinfo=b"\x00" * 404,
        idme=b"\x00" * 0x200000,
        meid=real_meid,
        reference_fdt=b"\x00" * 64,
        serial="ABCD0123EFGH4567",
    )
    mt8167_step.build_tee1(
        boot0=b"\x00" * 0x40000,
        data=data,
        donor_atf=b"\x00" * 1024,
        donor_preloader=b"\x00" * 1024,
        stock_dtb=b"\x00" * 64,
        tee1_backup=b"\x00" * 0x500000,
    )
    assert captured[0]["config"]["meid"] == real_meid


def test_crumpet_dispatches_write_root_adb_and_activate(
    *, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    source = tmp_path / "kit"
    source.mkdir()
    called: list[str] = []
    monkeypatch.setattr(
        mt8167_step,
        "stage_recovery",
        lambda **_: called.append("stage"),
    )
    monkeypatch.setattr(
        mt8167_step,
        "ensure_bootchain",
        lambda **_: called.append("ensure"),
    )
    monkeypatch.setattr(
        mt8167_step,
        "write_root_adb_slot",
        lambda **_: (called.append("write"), "b")[1],
    )
    monkeypatch.setattr(
        mt8167_step,
        "activate_slot",
        lambda **_: called.append("activate"),
    )
    monkeypatch.setattr(
        mt8167_step,
        "power_off",
        lambda: called.append("power_off"),
    )
    arm(monkeypatch=monkeypatch, values=STOCK_CRUMPET)
    monkeypatch.setattr(mt8167_step, "ENABLED", True)
    monkeypatch.setattr(mt8167_step, "say", lambda **_: None)
    result = mt8167_step.mt8167_step(
        phase=0,
        source=source,
        unlock=crumpet.ECHO_MT8167_V1_0_3,
    )
    assert result is True
    assert called == ["stage", "ensure", "write", "activate", "power_off"]


def test_doebrite_second_pass_dispatches_write_and_activate(
    *, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    source = tmp_path / "kit"
    source.mkdir()
    called: list[str] = []
    monkeypatch.setattr(
        mt8167_step,
        "stage_recovery",
        lambda **_: called.append("stage"),
    )
    monkeypatch.setattr(
        mt8167_step,
        "write_root_adb_slot",
        lambda **_: (called.append("write"), "b")[1],
    )
    monkeypatch.setattr(
        mt8167_step,
        "activate_slot",
        lambda **_: called.append("activate"),
    )
    monkeypatch.setattr(
        mt8167_step,
        "power_off",
        lambda: called.append("power_off"),
    )
    arm(monkeypatch=monkeypatch, values=STOCK)
    monkeypatch.setattr(mt8167_step, "ENABLED", True)
    monkeypatch.setattr(mt8167_step, "say", lambda **_: None)
    result = mt8167_step.mt8167_step(
        phase=1,
        source=source,
        unlock=doebrite.ECHO_MT8167_V1_0_3,
    )
    assert result is True
    assert called == ["stage", "write", "activate", "power_off"]


def test_enabled_flag_defaults_false() -> None:
    assert mt8167_step.ENABLED is False


def test_enabled_step_dispatches_stage_ensure_poweroff(
    *, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    source = tmp_path / "kit"
    source.mkdir()
    called: list[str] = []
    monkeypatch.setattr(
        mt8167_step,
        "stage_recovery",
        lambda **_: called.append("stage"),
    )
    monkeypatch.setattr(
        mt8167_step,
        "expand_boot_slots",
        lambda **_: called.append("expand"),
    )
    monkeypatch.setattr(
        mt8167_step,
        "power_off",
        lambda: called.append("power_off"),
    )
    arm(monkeypatch=monkeypatch, values=STOCK)
    monkeypatch.setattr(mt8167_step, "ENABLED", True)
    monkeypatch.setattr(mt8167_step, "say", lambda **_: None)
    result = mt8167_step.mt8167_step(
        phase=0,
        source=source,
        unlock=doebrite.ECHO_MT8167_V1_0_3,
    )
    assert result is True
    assert called == ["stage", "expand", "power_off"]


def test_ensure_bootchain_reads_nand_and_writes_bootchain(
    *,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
) -> None:
    monkeypatch.setattr(mt8167_step, "say", lambda **_: None)
    data = DeviceData(
        board_compatible=b"amzn,crumpet-pvt",
        devinfo=b"\x00" * 404,
        idme=b"\x00" * 0x200000,
        meid=None,
        reference_fdt=b"\x00" * 64,
        serial="ABCD0123EFGH4567",
    )
    monkeypatch.setattr(mt8167_step, "collect", lambda **_: data)
    monkeypatch.setattr(mt8167_step, "mtd_table", lambda: "fake-table")
    monkeypatch.setattr(
        mt8167_step,
        "mtd_partition",
        lambda **_: "/dev/mtd/mtd0",
    )
    monkeypatch.setattr(
        mt8167_step,
        "read_nand",
        lambda **_: b"\x00" * 0x500000,
    )
    backups: list[str] = []
    monkeypatch.setattr(
        mt8167_step,
        "save_backup",
        lambda *, data, name, work: (  # ruff: ignore[unused-lambda-argument]
            backups.append(name),
            work / f"{name}-backup.bin",
        )[1],
    )
    monkeypatch.setattr(
        mt8167_step,
        "load_donors",
        lambda **_: (b"\xaa" * 100, b"\xbb" * 200, b"\xcc" * 64),
    )
    monkeypatch.setattr(mt8167_step, "resolve_board", lambda **_: b"amzn,crumpet-pvt")
    monkeypatch.setattr(mt8167_step, "select_stock_dtb", lambda **_: b"\xdd" * 64)
    monkeypatch.setattr(mt8167_step, "build_tee1", lambda **_: FAKE_TEE1)
    monkeypatch.setattr(
        mt8167_step,
        "device_preloader",
        lambda **_: b"\x00" * 0x40000,
    )
    work = tmp_path / "mt8167-work"
    work.mkdir()
    monkeypatch.setattr(
        mt8167_step,
        "prepare_write",
        lambda **_: (
            work / "tee1.img",
            "a" * 64,
            work / "boot0.img",
            "b" * 64,
        ),
    )
    written: list[bool] = []
    monkeypatch.setattr(
        mt8167_step,
        "write_bootchain",
        lambda **_: written.append(True),
    )
    mt8167_step.ensure_bootchain(source=tmp_path, work=work)
    assert written == [True]
    assert "brhgptpl_0" in backups
    assert "tee1" in backups


def test_expand_boot_slots_patches_and_verifies(
    *, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    captured = _arm_expand(
        monkeypatch=monkeypatch, sixtyfour=False, status=["slot_a=C1 slot_b=C1"]
    )
    mt8167_step.expand_boot_slots(work=tmp_path)
    assert captured["written"] == b"\xee" * mt8167_step.BOOT0_SIZE
    assert captured["verified"] == mt8167_step.BOOT0_SIZE
    assert not any("bcb-success" in c for c in captured["commands"])


def test_expand_boot_slots_raises_when_repair_fails(
    *, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    _arm_expand(
        monkeypatch=monkeypatch,
        sixtyfour=True,
        status=["slot_a=41 slot_b=41", "slot_a=41 slot_b=41"],
    )
    with pytest.raises(FatalError, match="success bits not set"):
        mt8167_step.expand_boot_slots(work=tmp_path)


def test_expand_boot_slots_repairs_unset_bcb(
    *, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    captured = _arm_expand(
        monkeypatch=monkeypatch,
        sixtyfour=True,
        status=["slot_a=41 slot_b=41", "slot_a=C1 slot_b=C1"],
    )
    mt8167_step.expand_boot_slots(work=tmp_path)
    assert len([c for c in captured["commands"] if "bcb-success" in c]) == 2


def test_expand_boot_slots_skips_when_already_64m(
    *, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    captured = _arm_expand(
        monkeypatch=monkeypatch, sixtyfour=True, status=["slot_a=C1 slot_b=C1"]
    )
    mt8167_step.expand_boot_slots(work=tmp_path)
    assert captured["written"] is None
    assert captured["verified"] is None


def test_extract_kernel_parses_mtk_boot_img(
    *,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
) -> None:
    kernel_data = b"\x42" * 512
    boot = make_boot_img(kernel=kernel_data)
    ota_path = make_ota_zip(boot_img=boot, tmp_path=tmp_path)
    monkeypatch.setattr(mt8167_step, "fetch_ota", lambda **_: ota_path)

    class FakeComponent:
        ota_md5 = "fake"
        ota_path = "fake/donor.bin"
        sha256 = hashlib.sha256(kernel_data).hexdigest()
        size = len(kernel_data)

    result = mt8167_step.extract_kernel(component=FakeComponent())
    assert result == kernel_data


def test_extract_kernel_rejects_wrong_hash(
    *,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
) -> None:
    kernel_data = b"\x42" * 512
    boot = make_boot_img(kernel=kernel_data)
    ota_path = make_ota_zip(boot_img=boot, tmp_path=tmp_path)
    monkeypatch.setattr(mt8167_step, "fetch_ota", lambda **_: ota_path)

    class FakeComponent:
        ota_md5 = "fake"
        ota_path = "fake/donor.bin"
        sha256 = "0" * 64
        size = len(kernel_data)

    with pytest.raises(FatalError, match="kernel hash does not match"):
        mt8167_step.extract_kernel(component=FakeComponent())


def test_extract_kernel_rejects_wrong_size(
    *,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
) -> None:
    kernel_data = b"\x42" * 512
    boot = make_boot_img(kernel=kernel_data)
    ota_path = make_ota_zip(boot_img=boot, tmp_path=tmp_path)
    monkeypatch.setattr(mt8167_step, "fetch_ota", lambda **_: ota_path)

    class FakeComponent:
        ota_md5 = "fake"
        ota_path = "fake/donor.bin"
        sha256 = "0" * 64
        size = 999

    with pytest.raises(FatalError, match="kernel size does not match"):
        mt8167_step.extract_kernel(component=FakeComponent())


def test_fastboot_value_swallows_a_dead_port(
    *, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*, name: str) -> str:
        raise OSError(name)

    monkeypatch.setattr(name="getvar", target=mt8167_step, value=boom)
    assert mt8167_step.fastboot_value(name="product") == ""


def test_fetch_ota_rejects_bad_md5(
    *,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
) -> None:
    monkeypatch.setattr(mt8167_step, "CACHE", tmp_path)
    monkeypatch.setattr(mt8167_step, "say", lambda **_: None)
    monkeypatch.setattr(
        mt8167_step,
        "file_digest",
        lambda **_: "0" * 32,
    )

    reads = iter([b"bad-data", b""])

    response = type(
        "R",
        (),
        {
            "__enter__": lambda s: s,
            "__exit__": lambda *_: None,
            "read": lambda _, _size: next(reads),
        },
    )()

    def fake_urlopen(**_: object) -> object:
        return response

    monkeypatch.setattr(mt8167_step.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(FatalError, match="integrity check"):
        mt8167_step.fetch_ota(
            md5="expected-md5",
            url="https://example.com/donor.bin",
        )


def test_fetch_ota_returns_cached(
    *,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
) -> None:
    monkeypatch.setattr(mt8167_step, "CACHE", tmp_path)
    cached = tmp_path / "donor.bin"
    cached.write_bytes(b"ota-data")
    md5 = hashlib.md5(b"ota-data", usedforsecurity=False).hexdigest()
    monkeypatch.setattr(
        mt8167_step,
        "file_digest",
        lambda **_: md5,
    )
    result = mt8167_step.fetch_ota(
        md5=md5,
        url="https://example.com/donor.bin",
    )
    assert result == cached


def test_load_donors_extracts_from_ota(
    *,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
) -> None:
    profile_dir = tmp_path / "assets" / "bootchain"
    profile_dir.mkdir(parents=True)
    atf_data = b"\xbb" * 200
    tee1_data = atf_data + b"\x00" * 300
    profile = {
        "donor_ota": {
            "atf_size": len(atf_data),
            "ota_md5": "fakemd5",
            "url": "https://example.com/donor.bin",
        },
    }
    (profile_dir / "profile.json").write_text(json.dumps(profile))
    ota_path = tmp_path / "donor.bin"
    ota_path.write_bytes(_donor_ota(preloader=b"\xaa" * 100, tee1=tee1_data))
    monkeypatch.setattr(mt8167_step, "fetch_ota", lambda **_: ota_path)
    preloader, atf, kernel = mt8167_step.load_donors(source=tmp_path)
    assert preloader[:100] == b"\xaa" * 100
    assert atf == atf_data
    assert kernel == b"\xee" * 64


def test_load_kit_assets_reads_from_zip(
    *,
    tmp_path: pathlib.Path,
) -> None:
    shim = b"\xde\xad" * 10
    busybox = b"\x7fELF" + b"\x00" * 100
    manifest = {
        "slot_entry_sha256": hashlib.sha256(shim).hexdigest(),
    }
    source = tmp_path / "kit.zip"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("assets/root-adb/manifest.json", json.dumps(manifest))
        zf.writestr("assets/root-adb/slot-entry.bin", shim)
        zf.writestr("assets/root-adb/busybox", busybox)
    source.write_bytes(buf.getvalue())
    kit = mt8167_step.load_kit_assets(source=source)
    assert kit.shim == shim
    assert kit.busybox == busybox
    assert kit.manifest == manifest


def test_load_kit_assets_rejects_bad_shim_sha(
    *,
    tmp_path: pathlib.Path,
) -> None:
    source = tmp_path / "kit.zip"
    buf = io.BytesIO()
    manifest = {"slot_entry_sha256": "0" * 64}
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("assets/root-adb/manifest.json", json.dumps(manifest))
        zf.writestr("assets/root-adb/slot-entry.bin", b"\xff")
        zf.writestr("assets/root-adb/busybox", b"\x7fELF")
    source.write_bytes(buf.getvalue())
    with pytest.raises(FatalError, match="SHA-256 mismatch"):
        mt8167_step.load_kit_assets(source=source)


def test_load_kit_assets_rejects_non_elf_busybox(
    *,
    tmp_path: pathlib.Path,
) -> None:
    shim = b"\xab"
    source = tmp_path / "kit.zip"
    buf = io.BytesIO()
    manifest = {"slot_entry_sha256": hashlib.sha256(shim).hexdigest()}
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("assets/root-adb/manifest.json", json.dumps(manifest))
        zf.writestr("assets/root-adb/slot-entry.bin", shim)
        zf.writestr("assets/root-adb/busybox", b"not-elf")
    source.write_bytes(buf.getvalue())
    with pytest.raises(FatalError, match="not an ELF"):
        mt8167_step.load_kit_assets(source=source)


def test_ota_member_rejects_missing_file() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("other.img", b"x")
    with (
        zipfile.ZipFile(io.BytesIO(buf.getvalue())) as archive,
        pytest.raises(
            FatalError,
            match="no member",
        ),
    ):
        mt8167_step.ota_member(
            archive=archive,
            candidates=("missing.img",),
            names=frozenset(archive.namelist()),
        )


def test_parse_bcb_status_extracts_values() -> None:
    slot_a, slot_b = mt8167_step.parse_bcb_status(
        status="slot_a=C1 slot_b=81",
    )
    assert slot_a == 0xC1
    assert slot_b == 0x81


def test_parse_bcb_status_rejects_garbage() -> None:
    with pytest.raises(FatalError, match="cannot parse BCB status"):
        mt8167_step.parse_bcb_status(status="nonsense")


def test_power_off_handles_immediate_disconnect(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def raise_on_poweroff(*, command: str, timeout: float = 300) -> str:  # ruff: ignore[unused-function-argument]
        if "poweroff" in command:
            message = "gone"
            raise OSError(message)
        return ""

    monkeypatch.setattr(mt8167_step, "adb_shell", raise_on_poweroff)
    monkeypatch.setattr(mt8167_step, "adb_state", lambda: "")
    monkeypatch.setattr(mt8167_step, "say", lambda **_: None)
    mt8167_step.power_off()


def test_power_off_raises_on_timeout(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mt8167_step, "adb_shell", lambda **_: "")
    monkeypatch.setattr(mt8167_step, "adb_state", lambda: "recovery")
    monkeypatch.setattr(mt8167_step, "say", lambda **_: None)
    monkeypatch.setattr(mt8167_step, "DISCONNECT_TIMEOUT", 0)
    with pytest.raises(FatalError, match="still responds"):
        mt8167_step.power_off()


def test_power_off_syncs_and_waits_for_disconnect(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    commands: list[str] = []
    disconnect_after = 2

    def fake_adb_shell(*, command: str, timeout: float = 300) -> str:  # ruff: ignore[unused-function-argument]
        commands.append(command)
        return ""

    call_count = 0

    def fake_adb_state() -> str:
        nonlocal call_count
        call_count += 1
        if call_count >= disconnect_after:
            return ""
        return "recovery"

    monkeypatch.setattr(mt8167_step, "adb_shell", fake_adb_shell)
    monkeypatch.setattr(mt8167_step, "adb_state", fake_adb_state)
    monkeypatch.setattr(mt8167_step, "say", lambda **_: None)
    mt8167_step.power_off()
    assert commands[0] == "sync"
    assert commands[1] == "poweroff -f || reboot -p"


def test_read_host_adb_key_raises_when_missing(
    *,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
) -> None:
    monkeypatch.setattr(mt8167_step.pathlib.Path, "home", lambda: tmp_path)
    with pytest.raises(FatalError, match="no ADB public key"):
        mt8167_step.read_host_adb_key()


def test_read_host_adb_key_reads_file(
    *,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
) -> None:
    key_data = b"QAAAALm/key_data== user@host\n"
    android_dir = tmp_path / ".android"
    android_dir.mkdir()
    (android_dir / "adbkey.pub").write_bytes(key_data)
    monkeypatch.setattr(mt8167_step.pathlib.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(
        mt8167_step,
        "validate_adb_key",
        lambda raw: raw,
    )
    result = mt8167_step.read_host_adb_key()
    assert result == key_data


def test_read_system_files_mounts_and_reads(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    commands: list[str] = []

    def fake_adb_shell(**kwargs: object) -> str:
        command = str(kwargs["command"])
        commands.append(command)
        if "readlink" in command:
            return "/dev/ubi0_0"
        if "ubiblock" in command:
            return "/dev/block/ubiblock0_0"
        if "[ -f " in command:
            return "absent"
        return ""

    monkeypatch.setattr(mt8167_step, "adb_shell", fake_adb_shell)
    monkeypatch.setattr(mt8167_step, "say", lambda **_: None)
    monkeypatch.setattr(
        mt8167_step,
        "read_binary",
        lambda *, source: source.encode(),
    )
    files = mt8167_step.read_system_files(slot="a")
    assert any("mount" in c for c in commands)
    assert any("umount" in c for c in commands)
    for req in mt8167_step.REQUIRED_SYSTEM_FILES:
        assert req in files


def test_read_system_files_raises_on_bad_ubi(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        mt8167_step,
        "adb_shell",
        lambda **_: "garbage\n",
    )
    with pytest.raises(FatalError, match="cannot find UBI"):
        mt8167_step.read_system_files(slot="a")


def test_read_system_files_raises_on_no_block(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[int] = []

    def fake_adb(*, command: str, **_: object) -> str:
        calls.append(1)
        if "readlink" in command:
            return "/dev/ubi0_1\n"
        return "\n"

    monkeypatch.setattr(mt8167_step, "adb_shell", fake_adb)
    with pytest.raises(FatalError, match="no UBI block"):
        mt8167_step.read_system_files(slot="a")


def test_read_system_files_reads_required_and_optional(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shell_calls: list[str] = []

    def fake_adb(*, command: str, **_: object) -> str:
        shell_calls.append(command)
        if "readlink" in command:
            return "/dev/ubi0_1\n"
        if "ubiblock" in command:
            return "/dev/ubiblock0_1\n"
        if "mount -t squashfs" in command:
            return ""
        if "umount" in command:
            return ""
        if "present" in command:
            return "present\n"
        return ""

    monkeypatch.setattr(mt8167_step, "adb_shell", fake_adb)
    monkeypatch.setattr(
        mt8167_step,
        "read_binary",
        lambda *, source: source.encode(),
    )
    result = mt8167_step.read_system_files(slot="a")
    assert "sbin/adbd" in result
    assert "init.rc" in result
    assert "sepolicy" in result


def test_read_system_files_rejects_missing_ubi(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mt8167_step, "say", lambda **_: None)
    monkeypatch.setattr(
        mt8167_step,
        "adb_shell",
        lambda **_: "/dev/nope",
    )
    with pytest.raises(FatalError, match="cannot find UBI device"):
        mt8167_step.read_system_files(slot="a")


def test_read_system_files_rejects_missing_ubiblock(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    call_count = 0

    def fake_adb_shell(**_: object) -> str:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return "/dev/ubi0_0"
        return ""

    monkeypatch.setattr(mt8167_step, "say", lambda **_: None)
    monkeypatch.setattr(mt8167_step, "adb_shell", fake_adb_shell)
    with pytest.raises(FatalError, match="no UBI block device"):
        mt8167_step.read_system_files(slot="a")


def test_stage_recovery_boots_fastboot(
    *,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
) -> None:
    monkeypatch.setattr(mt8167_step, "say", lambda **_: None)
    monkeypatch.setattr(mt8167_step, "extract_kernel", lambda **_: FAKE_KERNEL)
    ramdisk_dir = tmp_path / "assets" / "recovery"
    ramdisk_dir.mkdir(parents=True)
    ramdisk = FAKE_RAMDISK
    (ramdisk_dir / mt8167_step.RAMDISK).write_bytes(ramdisk)
    monkeypatch.setattr(
        mt8167_step,
        "RAMDISK_SHA",
        hashlib.sha256(ramdisk).hexdigest(),
    )
    monkeypatch.setattr(mt8167_step, "recovery_bundle", lambda **_: b"bundle")
    fb = FakeFastboot()
    monkeypatch.setattr(mt8167_step, "attach", lambda: fb)
    monkeypatch.setattr(mt8167_step, "run", lambda **_: None)

    class FakeComponent:
        ota_md5 = "fake"
        ota_path = "fake/donor.bin"
        sha256 = "fake"
        size = 1024

    mt8167_step.stage_recovery(
        component=FakeComponent(),
        source=tmp_path,
        unlock=doebrite.ECHO_MT8167_V1_0_3,
    )
    assert fb.did == ["hand_off", "close"]


def test_stage_recovery_rejects_bad_ramdisk(
    *,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
) -> None:
    monkeypatch.setattr(mt8167_step, "say", lambda **_: None)
    monkeypatch.setattr(mt8167_step, "extract_kernel", lambda **_: FAKE_KERNEL)
    ramdisk_dir = tmp_path / "assets" / "recovery"
    ramdisk_dir.mkdir(parents=True)
    (ramdisk_dir / mt8167_step.RAMDISK).write_bytes(b"wrong")

    class FakeComponent:
        ota_md5 = "fake"
        ota_path = "fake/donor.bin"
        sha256 = "fake"
        size = 1024

    with pytest.raises(FatalError, match="ramdisk does not match"):
        mt8167_step.stage_recovery(
            component=FakeComponent(),
            source=tmp_path,
            unlock=doebrite.ECHO_MT8167_V1_0_3,
        )


def test_the_wrong_bootloader_is_refused(*, monkeypatch: pytest.MonkeyPatch) -> None:
    arm(
        monkeypatch=monkeypatch,
        values={**STOCK, "lk_build_desc": "beef-20200101_000000"},
    )
    with pytest.raises(FatalError, match="brick"):
        mt8167_step.gate(unlock=doebrite.ECHO_MT8167_V1_0_3)


def test_the_wrong_product_is_refused(*, monkeypatch: pytest.MonkeyPatch) -> None:
    arm(monkeypatch=monkeypatch, values={**STOCK, "product": "CRUMPET"})
    with pytest.raises(FatalError, match="DOEBRITE"):
        mt8167_step.gate(unlock=doebrite.ECHO_MT8167_V1_0_3)


def test_wrap_for_doebrite_reads_lk_and_calls_wrap(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mt8167_step, "say", lambda **_: None)
    monkeypatch.setattr(
        mt8167_step,
        "mtd_partition",
        lambda **_: "/dev/mtd2",
    )
    monkeypatch.setattr(
        mt8167_step,
        "read_nand",
        lambda **_: b"\xaa" * 100,
    )
    monkeypatch.setattr(
        mt8167_step,
        "wrap_boot_image",
        lambda **_: b"\xdd" * 200,
    )
    result = mt8167_step.wrap_for_doebrite(
        boot_img=b"\xab" * 50,
        slot="b",
        table='mtd2: 00180000 00040000 "lk_a"',
    )
    assert result == b"\xdd" * 200


def test_write_boot_slot_full_flow(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    image = b"\xaa" * 256
    steps: list[str] = []
    monkeypatch.setattr(mt8167_step, "say", lambda **_: None)
    monkeypatch.setattr(
        mt8167_step,
        "mtd_table",
        lambda: 'mtd1: 00f40000 00040000 "boot_b"',
    )
    monkeypatch.setattr(
        mt8167_step,
        "mtd_partition",
        lambda **_: "/dev/mtd1",
    )
    monkeypatch.setattr(
        mt8167_step,
        "nand_write_blocks",
        lambda **_: steps.append("write"),
    )
    monkeypatch.setattr(
        mt8167_step,
        "flush_caches",
        lambda: steps.append("flush"),
    )
    monkeypatch.setattr(
        mt8167_step,
        "verify_full",
        lambda **_: steps.append("verify"),
    )
    mt8167_step.write_boot_slot(image=image, slot="b")
    assert steps == ["write", "flush", "verify"]


def test_write_boot_slot_raises_on_mismatch(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mt8167_step, "say", lambda **_: None)
    monkeypatch.setattr(
        mt8167_step,
        "mtd_table",
        lambda: 'mtd1: 00f40000 00040000 "boot_b"',
    )
    monkeypatch.setattr(
        mt8167_step,
        "mtd_partition",
        lambda **_: "/dev/mtd1",
    )
    monkeypatch.setattr(mt8167_step, "nand_write_blocks", lambda **_: None)
    monkeypatch.setattr(mt8167_step, "flush_caches", lambda: None)
    monkeypatch.setattr(
        mt8167_step,
        "verify_full",
        _raise_mismatch,
    )
    with pytest.raises(FatalError, match="read-back mismatch"):
        mt8167_step.write_boot_slot(image=b"\xaa", slot="b")


def test_write_root_adb_slot_reads_inactive_and_returns_target(
    *,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
) -> None:
    monkeypatch.setattr(mt8167_step, "say", lambda **_: None)
    monkeypatch.setattr(
        mt8167_step,
        "adb_shell",
        lambda **_: "a",
    )
    monkeypatch.setattr(
        mt8167_step,
        "read_system_files",
        lambda **_: {"sbin/adbd": b"x"},
    )
    monkeypatch.setattr(
        mt8167_step,
        "mtd_table",
        lambda: 'mtd1: 00f40000 "boot_b"',
    )
    monkeypatch.setattr(
        mt8167_step,
        "mtd_partition",
        lambda **_: "/dev/mtd1",
    )
    monkeypatch.setattr(
        mt8167_step,
        "read_nand",
        lambda **_: b"\x00" * 16,
    )
    monkeypatch.setattr(
        mt8167_step,
        "read_host_adb_key",
        lambda: b"pubkey",
    )
    monkeypatch.setattr(
        mt8167_step,
        "load_kit_assets",
        lambda **_: mt8167_step.KitAssets(
            busybox=b"\x00",
            manifest={},
            shim=b"\x00",
        ),
    )
    monkeypatch.setattr(
        mt8167_step,
        "build_root_adb_image",
        lambda *_a, **_k: b"\xab" * 100,
    )
    written: list[tuple[bytes, str]] = []
    monkeypatch.setattr(
        mt8167_step,
        "write_boot_slot",
        lambda *, image, slot: written.append((image, slot)),
    )
    result = mt8167_step.write_root_adb_slot(
        device_name="crumpet",
        source=tmp_path,
    )
    assert result == "b"
    assert written == [(b"\xab" * 100, "b")]


def test_write_root_adb_slot_rejects_bad_active_slot(
    *,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
) -> None:
    monkeypatch.setattr(mt8167_step, "say", lambda **_: None)
    monkeypatch.setattr(
        mt8167_step,
        "adb_shell",
        lambda **_: "c",
    )
    with pytest.raises(FatalError, match="unexpected active slot"):
        mt8167_step.write_root_adb_slot(
            device_name="crumpet",
            source=tmp_path,
        )


def test_write_root_adb_slot_wraps_for_doebrite(
    *,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
) -> None:
    monkeypatch.setattr(mt8167_step, "say", lambda **_: None)
    monkeypatch.setattr(
        mt8167_step,
        "adb_shell",
        lambda **_: "a",
    )
    monkeypatch.setattr(
        mt8167_step,
        "read_system_files",
        lambda **_: {"sbin/adbd": b"x"},
    )
    monkeypatch.setattr(
        mt8167_step,
        "mtd_table",
        lambda: 'mtd1: 00f40000 "boot_b"',
    )
    monkeypatch.setattr(
        mt8167_step,
        "mtd_partition",
        lambda **_: "/dev/mtd1",
    )
    monkeypatch.setattr(
        mt8167_step,
        "read_nand",
        lambda **_: b"\x00" * 16,
    )
    monkeypatch.setattr(
        mt8167_step,
        "read_host_adb_key",
        lambda: b"pubkey",
    )
    monkeypatch.setattr(
        mt8167_step,
        "load_kit_assets",
        lambda **_: mt8167_step.KitAssets(
            busybox=b"\x00",
            manifest={},
            shim=b"\x00",
        ),
    )
    monkeypatch.setattr(
        mt8167_step,
        "build_root_adb_image",
        lambda *_a, **_k: b"\xab" * 100,
    )
    wrapped: list[bytes] = []
    monkeypatch.setattr(
        mt8167_step,
        "wrap_for_doebrite",
        lambda **_: (wrapped.append(b"\xcd"), b"\xcd" * 200)[1],
    )
    written: list[tuple[bytes, str]] = []
    monkeypatch.setattr(
        mt8167_step,
        "write_boot_slot",
        lambda *, image, slot: written.append((image, slot)),
    )
    result = mt8167_step.write_root_adb_slot(
        device_name="doebrite",
        source=tmp_path,
    )
    assert result == "b"
    assert len(wrapped) == 1
    assert written == [(b"\xcd" * 200, "b")]
