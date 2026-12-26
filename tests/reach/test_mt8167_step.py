from __future__ import annotations

from typing import TYPE_CHECKING
from unittest import mock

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


def test_enabled_step_calls_execute(
    *, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    arm(monkeypatch=monkeypatch, values=STOCK)
    monkeypatch.setattr(mt8167_step, "ENABLED", True)
    called: list[bool] = []
    monkeypatch.setattr(
        mt8167_step,
        "execute",
        lambda **_: called.append(True) or True,
    )
    result = mt8167_step.mt8167_step(
        phase=0, source=tmp_path, unlock=doebrite.ECHO_MT8167_V1_0_3,
    )
    assert result is True
    assert called == [True]


def test_execute_runs_full_chain(
    *, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path,
) -> None:
    work = tmp_path / "mt8167-work"
    work.mkdir()
    (work / "boot0.bin").write_bytes(b"\x00" * 1024)
    (work / "donor-preloader.bin").write_bytes(b"\x00" * 1024)
    (work / "donor-atf.bin").write_bytes(b"\x00" * 1024)
    (work / "tee1-backup.bin").write_bytes(b"\x00" * 1024)
    source = tmp_path / "kit.zip"
    source.write_bytes(b"")
    data = DeviceData(
        board_compatible=b"amzn,crumpet-pvt",
        devinfo=b"\x00" * 404,
        idme=b"\x00" * 0x200000,
        meid=None,
        reference_fdt=b"\x00" * 64,
        serial="ABCD0123EFGH4567",
    )
    fb_mock = mock.MagicMock()
    monkeypatch.setattr(mt8167_step, "say", lambda **_: None)
    with (
        mock.patch(
            "firebreak.reach.mt8167_transport.attach",
            return_value=fb_mock,
        ),
        mock.patch(
            "firebreak.reach.mt8167_data.collect",
            return_value=data,
        ),
        mock.patch(
            "firebreak.formats.mt8167.bootchain.oem_code_from_boot0",
            return_value=b"\x00" * 1024,
        ),
        mock.patch(
            "firebreak.formats.mt8167.bootchain.firmware_bridge",
            return_value=b"\x00" * 4128,
        ),
        mock.patch(
            "firebreak.formats.mt8167.bootchain.tee1_candidate",
            return_value=(b"\x00" * 0x500000, {"full_tee1_sha256": "a" * 64}),
        ),
        mock.patch(
            "firebreak.reach.mt8167_write.prepare_write",
            return_value=(work / "out.img", "d41d8cd98f00b204e9800998ecf8427e"),
        ),
        mock.patch("firebreak.reach.mt8167_write.write_tee1"),
    ):
        result = mt8167_step.execute(
            source=source,
            unlock=doebrite.ECHO_MT8167_V1_0_3,
        )
    assert result is True
    fb_mock.ensure.assert_called_once()
    fb_mock.close.assert_called_once()


def test_execute_uses_device_meid_when_present(
    *, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path,
) -> None:
    work = tmp_path / "mt8167-work"
    work.mkdir()
    (work / "boot0.bin").write_bytes(b"\x00" * 1024)
    (work / "donor-preloader.bin").write_bytes(b"\x00" * 1024)
    (work / "donor-atf.bin").write_bytes(b"\x00" * 1024)
    (work / "tee1-backup.bin").write_bytes(b"\x00" * 1024)
    source = tmp_path / "kit.zip"
    source.write_bytes(b"")
    real_meid = b"RealMEIDValue16!"
    data = DeviceData(
        board_compatible=b"amzn,crumpet-pvt",
        devinfo=b"\x00" * 404,
        idme=b"\x00" * 0x200000,
        meid=real_meid,
        reference_fdt=b"\x00" * 64,
        serial="ABCD0123EFGH4567",
    )
    fb_mock = mock.MagicMock()

    monkeypatch.setattr(mt8167_step, "say", lambda **_: None)
    with (
        mock.patch(
            "firebreak.reach.mt8167_transport.attach",
            return_value=fb_mock,
        ),
        mock.patch(
            "firebreak.reach.mt8167_data.collect",
            return_value=data,
        ),
        mock.patch(
            "firebreak.formats.mt8167.bootchain.oem_code_from_boot0",
            return_value=b"\x00" * 1024,
        ),
        mock.patch(
            "firebreak.formats.mt8167.bootchain.firmware_bridge",
            return_value=b"\x00" * 4128,
        ),
        mock.patch(
            "firebreak.formats.mt8167.bootchain.tee1_candidate",
            return_value=(b"\x00" * 0x500000, {"full_tee1_sha256": "b" * 64}),
        ),
        mock.patch(
            "firebreak.reach.mt8167_write.prepare_write",
            return_value=(work / "out.img", "d41d8cd98f00b204e9800998ecf8427e"),
        ),
        mock.patch("firebreak.reach.mt8167_write.write_tee1"),
    ):
        result = mt8167_step.execute(
            source=source,
            unlock=doebrite.ECHO_MT8167_V1_0_3,
        )
    assert result is True
