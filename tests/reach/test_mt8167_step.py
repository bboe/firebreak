from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from firebreak.devices import crumpet, doebrite
from firebreak.reach import mt8167_step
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
    with pytest.raises(FatalError, match="echo-mt8167-installer"):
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
