from __future__ import annotations

import hashlib
import io
import json
import struct
import subprocess
import zipfile
from typing import TYPE_CHECKING

import pytest

from firebreak.devices import crumpet, doebrite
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
    "product": "OKAYDOEBRITE",
    "unlock_status": "false",
}
STOCK_CRUMPET = {
    "lk_build_desc": "6f7225e-20230407_002912",
    "product": "OKAYCRUMPET",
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
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("boot.img", boot_img)
        zf.writestr("images/preloader.img", b"\xaa" * 100)
        zf.writestr("images/tz.img", b"\xbb" * 200)
    path.write_bytes(buf.getvalue())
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
    monkeypatch.setattr(mt8167_step, "firmware_bridge", lambda: b"\x00" * 4128)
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
    monkeypatch.setattr(mt8167_step, "firmware_bridge", lambda: b"\x00" * 4128)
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
        "ensure_bootchain",
        lambda **_: called.append("ensure"),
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
    assert called == ["stage", "ensure", "power_off"]


def test_ensure_bootchain_reads_nand_and_writes_tee1(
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
    monkeypatch.setattr(
        mt8167_step,
        "load_donors",
        lambda **_: (b"\xaa" * 100, b"\xbb" * 200),
    )
    monkeypatch.setattr(mt8167_step, "build_tee1", lambda **_: FAKE_TEE1)
    work = tmp_path / "mt8167-work"
    work.mkdir()
    monkeypatch.setattr(
        mt8167_step,
        "prepare_write",
        lambda **_: (work / "out.img", "d41d8cd98f00b204e9800998ecf8427e"),
    )
    written: list[bool] = []
    monkeypatch.setattr(
        mt8167_step,
        "write_tee1",
        lambda **_: written.append(True),
    )
    mt8167_step.ensure_bootchain(source=tmp_path, work=work)
    assert written == [True]


def test_erase_boot_slot_raises_on_no_confirm(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mt8167_step, "adb_shell", lambda **_: "")
    with pytest.raises(FatalError, match=r"erase.*did not confirm"):
        mt8167_step.erase_boot_slot(node="/dev/mtd1", slot="a")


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


def test_flush_boot_caches_raises_on_no_confirm(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mt8167_step, "adb_shell", lambda **_: "")
    with pytest.raises(FatalError, match="cache flush did not confirm"):
        mt8167_step.flush_boot_caches()


def test_load_donors_extracts_from_ota(
    *,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
) -> None:
    profile_dir = tmp_path / "assets" / "bootchain"
    profile_dir.mkdir(parents=True)
    profile = {
        "donor_ota": {
            "ota_md5": "fakemd5",
            "url": "https://example.com/donor.bin",
        },
    }
    (profile_dir / "profile.json").write_text(json.dumps(profile))
    ota_path = tmp_path / "donor.bin"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("images/preloader.img", b"\xaa" * 100)
        zf.writestr("images/tz.img", b"\xbb" * 200)
    ota_path.write_bytes(buf.getvalue())
    monkeypatch.setattr(mt8167_step, "fetch_ota", lambda **_: ota_path)
    preloader, atf = mt8167_step.load_donors(source=tmp_path)
    assert preloader == b"\xaa" * 100
    assert atf == b"\xbb" * 200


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


def test_nand_write_boot_raises_on_no_confirm(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mt8167_step, "adb_shell", lambda **_: "")
    with pytest.raises(FatalError, match=r"nandwrite.*did not confirm"):
        mt8167_step.nand_write_boot(
            node="/dev/mtd1",
            remote="/tmp/boot.img",
            slot="a",
        )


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


def test_push_boot_image_retries_and_fails(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts: list[int] = []

    def fake_run(**_: object) -> subprocess.CompletedProcess:
        attempts.append(1)
        return subprocess.CompletedProcess(args=[], returncode=1)

    monkeypatch.setattr(mt8167_step, "run", fake_run)
    monkeypatch.setattr(mt8167_step, "adb_shell", lambda **_: "")
    with pytest.raises(FatalError, match="did not reach the device"):
        mt8167_step.push_boot_image(
            image=b"\xaa" * 10,
            remote="/tmp/boot.img",
        )
    assert len(attempts) == mt8167_step.NAND_PUSH_TRIES


def test_push_boot_image_succeeds_on_first_try(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pushed: list[str] = []

    def fake_run(
        **kwargs: object,
    ) -> subprocess.CompletedProcess:
        pushed.append(str(kwargs.get("arguments", [""])[-1]))
        return subprocess.CompletedProcess(args=[], returncode=0)

    monkeypatch.setattr(mt8167_step, "run", fake_run)
    mt8167_step.push_boot_image(image=b"\xaa" * 10, remote="/tmp/boot.img")
    assert len(pushed) == 1


def test_read_back_boot_md5_raises_on_truncated(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mt8167_step, "adb_shell", lambda **_: "abc")
    with pytest.raises(FatalError, match="could not be read back"):
        mt8167_step.read_back_boot_md5(node="/dev/mtd1", size=100)


def test_read_back_boot_md5_returns_hash(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        mt8167_step,
        "adb_shell",
        lambda **_: "d41d8cd98f00b204e9800998ecf8427e  -\n",
    )
    result = mt8167_step.read_back_boot_md5(node="/dev/mtd1", size=100)
    assert result == "d41d8cd98f00b204e9800998ecf8427e"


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
    arm(monkeypatch=monkeypatch, values={**STOCK, "product": "OKAYCRUMPET"})
    with pytest.raises(FatalError, match="OKAYDOEBRITE"):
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
    md5 = hashlib.md5(image, usedforsecurity=False).hexdigest()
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
        "push_boot_image",
        lambda **_: steps.append("push"),
    )
    monkeypatch.setattr(
        mt8167_step,
        "erase_boot_slot",
        lambda **_: steps.append("erase"),
    )
    monkeypatch.setattr(
        mt8167_step,
        "nand_write_boot",
        lambda **_: steps.append("write"),
    )
    monkeypatch.setattr(
        mt8167_step,
        "flush_boot_caches",
        lambda: steps.append("flush"),
    )
    monkeypatch.setattr(
        mt8167_step,
        "read_back_boot_md5",
        lambda **_: md5,
    )
    mt8167_step.write_boot_slot(image=image, slot="b")
    assert steps == ["push", "erase", "write", "flush"]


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
    monkeypatch.setattr(mt8167_step, "push_boot_image", lambda **_: None)
    monkeypatch.setattr(mt8167_step, "erase_boot_slot", lambda **_: None)
    monkeypatch.setattr(mt8167_step, "nand_write_boot", lambda **_: None)
    monkeypatch.setattr(mt8167_step, "flush_boot_caches", lambda: None)
    monkeypatch.setattr(
        mt8167_step,
        "read_back_boot_md5",
        lambda **_: "0" * 32,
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
