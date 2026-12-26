from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from firebreak.devices import crumpet, doebrite
from firebreak.reach import mt8167_step
from firebreak.reach.mt8167_data import DeviceData
from firebreak.ui import FatalError

if TYPE_CHECKING:
    import pathlib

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


def arm(
    *, fastboot: bool = True, monkeypatch: pytest.MonkeyPatch, values: dict[str, str]
) -> None:
    monkeypatch.setattr(name="in_fastboot", target=mt8167_step, value=lambda: fastboot)
    monkeypatch.setattr(
        name="getvar", target=mt8167_step, value=lambda *, name: values[name]
    )


class FakeFastboot:
    def __init__(self) -> None:
        self.did: list[str] = []

    def ensure(self, **_: object) -> None:
        self.did.append("ensure")

    def close(self) -> None:
        self.did.append("close")


TEE1_RESULT = (b"\x00" * 0x500000, {"full_tee1_sha256": "a" * 64})


def arm_enabled(
    *,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
    values: dict[str, str],
) -> FakeFastboot:
    arm(monkeypatch=monkeypatch, values=values)
    monkeypatch.setattr(mt8167_step, "ENABLED", True)
    monkeypatch.setattr(mt8167_step, "say", lambda **_: None)
    work = tmp_path / "mt8167-work"
    work.mkdir()
    fb = FakeFastboot()
    monkeypatch.setattr(mt8167_step, "attach", lambda: fb)
    data = DeviceData(
        board_compatible=b"amzn,crumpet-pvt",
        devinfo=b"\x00" * 404,
        idme=b"\x00" * 0x200000,
        meid=None,
        reference_fdt=b"\x00" * 64,
        serial="ABCD0123EFGH4567",
    )
    monkeypatch.setattr(mt8167_step, "collect", lambda **_: data)
    monkeypatch.setattr(mt8167_step, "build_tee1", lambda **_: TEE1_RESULT)
    monkeypatch.setattr(
        mt8167_step,
        "prepare_write",
        lambda **_: (work / "out.img", "d41d8cd98f00b204e9800998ecf8427e"),
    )
    monkeypatch.setattr(mt8167_step, "write_tee1", lambda **_: None)
    return fb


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


def test_an_already_unlocked_device_is_refused(
    *, monkeypatch: pytest.MonkeyPatch
) -> None:
    arm(monkeypatch=monkeypatch, values={**STOCK, "unlock_status": "true"})
    with pytest.raises(FatalError, match="locked bootloader"):
        mt8167_step.gate(unlock=doebrite.ECHO_MT8167_V1_0_3)


def test_fastboot_value_swallows_a_dead_port(
    *, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*, name: str) -> str:
        raise OSError(name)

    monkeypatch.setattr(name="getvar", target=mt8167_step, value=boom)
    assert mt8167_step.fastboot_value(name="product") == ""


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


def test_enabled_flag_defaults_false() -> None:
    assert mt8167_step.ENABLED is False


def test_enabled_step_runs_full_chain(
    *, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    source = tmp_path / "kit.zip"
    source.write_bytes(b"")
    fb = arm_enabled(monkeypatch=monkeypatch, tmp_path=tmp_path, values=STOCK)
    result = mt8167_step.mt8167_step(
        phase=0, source=source, unlock=doebrite.ECHO_MT8167_V1_0_3,
    )
    assert result is True
    assert fb.did == ["ensure", "close"]


def test_build_tee1_uses_device_meid_when_present(
    *, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path,
) -> None:
    work = tmp_path / "mt8167-work"
    work.mkdir()
    names = ("boot0.bin", "donor-preloader.bin", "donor-atf.bin", "tee1-backup.bin")
    for name in names:
        (work / name).write_bytes(b"\x00" * 1024)
    real_meid = b"RealMEIDValue16!"
    captured: list[dict[str, object]] = []

    def fake_candidate(**kwargs: object) -> tuple[bytes, dict[str, str]]:
        captured.append(kwargs)
        return (b"\x00" * 0x500000, {"full_tee1_sha256": "b" * 64})

    monkeypatch.setattr(
        mt8167_step, "oem_code_from_boot0", lambda **_: b"\x00" * 1024,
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
    mt8167_step.build_tee1(data=data, work=work)
    assert captured[0]["config"]["meid"] == real_meid


def test_build_tee1_falls_back_to_dummy_meid(
    *, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path,
) -> None:
    work = tmp_path / "mt8167-work"
    work.mkdir()
    names = ("boot0.bin", "donor-preloader.bin", "donor-atf.bin", "tee1-backup.bin")
    for name in names:
        (work / name).write_bytes(b"\x00" * 1024)
    captured: list[dict[str, object]] = []

    def fake_candidate(**kwargs: object) -> tuple[bytes, dict[str, str]]:
        captured.append(kwargs)
        return (b"\x00" * 0x500000, {"full_tee1_sha256": "c" * 64})

    monkeypatch.setattr(
        mt8167_step, "oem_code_from_boot0", lambda **_: b"\x00" * 1024,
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
    mt8167_step.build_tee1(data=data, work=work)
    assert captured[0]["config"]["meid"] == mt8167_step.DUMMY_MEID
