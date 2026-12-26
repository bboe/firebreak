from __future__ import annotations

import contextlib
import subprocess
from typing import TYPE_CHECKING

from firebreak.reach.host import getvar, in_fastboot
from firebreak.ui import FatalError, again, say, title

if TYPE_CHECKING:
    import pathlib

    from firebreak.plugin import Unlock

ENABLED = False
FASTBOOT_PRODUCTS = {"crumpet": "OKAYCRUMPET", "doebrite": "OKAYDOEBRITE"}


def fastboot_value(*, name: str) -> str:
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        return getvar(name=name)
    return ""


def gate(*, unlock: Unlock) -> None:
    if not in_fastboot():
        raise FatalError(
            message=f"the {title()} is not in fastboot, where its root starts."
            f" {unwritten()} " + again()
        )
    product = fastboot_value(name="product")
    want = FASTBOOT_PRODUCTS[unlock.device.name]
    if product != want:
        raise FatalError(
            message=f"fastboot names this {product or '<none>'!r}, not {want!r}, so"
            f" it is not the {unlock.device.title} this root is for. {unwritten()}"
            " Unplug it."
        )
    build = fastboot_value(name="lk_build_desc")
    if build != unlock.little_kernel:
        raise FatalError(
            message=f"the {title()} runs bootloader {build or '<none>'!r}, which is"
            f" not the {unlock.little_kernel!r} this root was measured against. A"
            f" root built for another bootloader can brick a locked NAND Echo that"
            f" has no bootrom to recover from. {unwritten()} Unplug it."
        )
    if fastboot_value(name="unlock_status").lower() != "false":
        raise FatalError(
            message=f"the {title()} does not report a locked bootloader, so this is"
            f" not a stock Echo this root expects. {unwritten()} Unplug it."
        )


def mt8167_step(*, phase: int, source: pathlib.Path, unlock: Unlock) -> bool:
    gate(unlock=unlock)
    passes = unlock.passes
    steps = ", ".join(step.label for step in passes[phase])
    note = f", pass {phase + 1} of {len(passes)}" if len(passes) > 1 else ""
    say(
        text=f"The {title()} is a stock {unlock.device.title} in fastboot, ready for"
        f" {unlock.name}{note}: {steps}."
    )
    if not ENABLED:
        raise FatalError(
            message=not_enabled(source=source, unlock=unlock),
        )
    return execute(source=source, unlock=unlock)


def execute(*, source: pathlib.Path, unlock: Unlock) -> bool:
    from firebreak.formats.mt8167.bootchain import (  # ruff: ignore[import-outside-top-level]
        DUMMY_MEID,
        firmware_bridge,
        oem_code_from_boot0,
        tee1_candidate,
    )
    from firebreak.reach.mt8167_data import collect  # ruff: ignore[import-outside-top-level]
    from firebreak.reach.mt8167_transport import attach  # ruff: ignore[import-outside-top-level]
    from firebreak.reach.mt8167_write import prepare_write, write_tee1  # ruff: ignore[import-outside-top-level]

    work = source.parent / "mt8167-work"
    say(text="booting the RAM recovery over fastboot")
    fb = attach()
    fb.ensure(board=unlock.device.name, bundle_size=0)
    fb.close()
    say(text="capturing device data from the RAM recovery")
    data = collect(work=work)
    say(text="building the TEE1 bootchain candidate")
    boot0 = (work / "boot0.bin").read_bytes()
    oem = oem_code_from_boot0(boot0=boot0)
    bridge = firmware_bridge()
    meid = data.meid if data.meid is not None else DUMMY_MEID
    config: dict[str, object] = {
        "dtb": data.reference_fdt,
        "bridge": bridge,
        "meid": meid,
        "oem": oem,
        "donor": (work / "donor-preloader.bin").read_bytes(),
        "initrd_end_offset": 0x104,
    }
    tee1_backup = (work / "tee1-backup.bin").read_bytes()
    donor_pre = (work / "donor-preloader.bin").read_bytes()
    donor_atf = (work / "donor-atf.bin").read_bytes()
    tee1, manifest = tee1_candidate(
        config=config,
        tee1_backup=tee1_backup,
        donor_preloader=donor_pre,
        donor_atf=donor_atf,
    )
    say(text=f"TEE1 built: {manifest['full_tee1_sha256'][:16]}…")
    image, md5 = prepare_write(tee1=tee1, work=work)
    write_tee1(image=image, image_md5=md5)
    say(text="TEE1 written and verified; reboot to complete")
    return True


def not_enabled(*, source: pathlib.Path, unlock: Unlock) -> str:
    return (
        f"rooting the {unlock.device.title} starts a RAM recovery over fastboot,"
        " attaches the raw NAND, and writes the unused boot slot, the route"
        " Devily0204 found and firebreak carries in its own right (credit to them"
        f" for it). firebreak has fetched and verified the kit ({source.name}),"
        " whose release hash covers the RAM recovery, busybox and blobs, but the"
        " on-device write is not enabled in this build: it has not been proven on"
        " hardware, and a locked MT8167 NAND Echo has no bootrom or recovery slot"
        " to fall back on if a write goes wrong. Until a supervised run on a"
        " physical Echo confirms it, firebreak writes nothing."
    )


def unwritten() -> str:
    return "Nothing was written."
