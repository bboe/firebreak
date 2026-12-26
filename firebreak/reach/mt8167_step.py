from __future__ import annotations

import contextlib
import hashlib
import http.client
import json
import re
import struct
import subprocess
import time
import urllib.request
import zipfile
from typing import TYPE_CHECKING

from firebreak.cache import CACHE
from firebreak.cache import digest as file_digest
from firebreak.formats.mt8167.bootchain import (
    TEE1_SIZE,
    firmware_bridge,
    oem_code_from_boot0,
    tee1_candidate,
)
from firebreak.formats.mt8167.bundle import recovery_bundle
from firebreak.formats.mt8167.firmware import mtd_partition
from firebreak.plugin import (
    ActivateSlot,
    EnsureBootchain,
    PowerOff,
    StageRamRecovery,
    WriteRootAdbSlot,
)
from firebreak.reach.host import adb_shell, adb_state, getvar, in_fastboot, run
from firebreak.reach.mt8167_data import (
    BOOT0_NAME,
    BOOT0_SIZE,
    DeviceData,
    collect,
    mtd_table,
    read_nand,
)
from firebreak.reach.mt8167_transport import attach
from firebreak.reach.mt8167_write import TEE1_NAME, prepare_write, write_tee1
from firebreak.ui import FatalError, again, say, title

if TYPE_CHECKING:
    import pathlib

    from firebreak.plugin import OtaComponent, Unlock

ACTIVE_SLOT_SCRIPT = "/sbin/crumpet-active-slot.sh"
BCB_HELPER = "/sbin/crumpet-rollback-mtd"
BCB_SUCCESS_MASK = 0x80
CDN_BASE = "https://d1s31zyz7dcc2d.cloudfront.net/"
DISCONNECT_TIMEOUT = 45
DUMMY_MEID = b"EchoMuseDummyID1"
ENABLED = False
FASTBOOT_PRODUCTS = {"crumpet": "OKAYCRUMPET", "doebrite": "OKAYDOEBRITE"}
MISC_NAME = "misc"
MISC_SIZE = 0x200000
MTK_HEADER = 0x200
MTK_MAGIC = b"\x88\x16\x88\x58"
OTA_TIMEOUT = 600
POWEROFF_TIMEOUT = 15
RAMDISK = "crumpet-initramfs.cpio.gz"
RAMDISK_SHA = "b0be44adffbc4d0b33eaeed186e16eda324fd08b3b6191d45a058220595f1191"
RECOVERY_TIMEOUT = 180


def activate_slot(*, slot: str, device_name: str) -> None:
    if slot not in {"a", "b"}:
        raise FatalError(message=f"invalid target slot: {slot!r}")
    say(text=f"activating slot {slot}")
    table = mtd_table()
    misc = mtd_partition(name=MISC_NAME, size=MISC_SIZE, table=table)
    adb_shell(command=f"{BCB_HELPER} bcb-activate {misc} {slot}")
    if device_name == "doebrite":
        other = "b" if slot == "a" else "a"
        adb_shell(command=f"{BCB_HELPER} bcb-success {misc} {slot}")
        adb_shell(command=f"{BCB_HELPER} bcb-success {misc} {other}")
        status = adb_shell(command=f"{BCB_HELPER} bcb-status {misc}")
        slot_a, slot_b = parse_bcb_status(status=status)
        if not (slot_a & BCB_SUCCESS_MASK and slot_b & BCB_SUCCESS_MASK):
            raise FatalError(
                message=f"BCB success bits not set: a={slot_a:#04x} b={slot_b:#04x}"
            )
    result = adb_shell(command=ACTIVE_SLOT_SCRIPT)
    if result != slot:
        raise FatalError(
            message=f"slot activation failed: expected {slot!r}, got {result!r}"
        )


def build_tee1(
    *,
    boot0: bytes,
    data: DeviceData,
    donor_atf: bytes,
    donor_preloader: bytes,
    tee1_backup: bytes,
) -> tuple[bytes, dict[str, object]]:
    config: dict[str, object] = {
        "dtb": data.reference_fdt,
        "bridge": firmware_bridge(),
        "meid": data.meid if data.meid is not None else DUMMY_MEID,
        "oem": oem_code_from_boot0(boot0=boot0),
        "donor": donor_preloader,
        "initrd_end_offset": 0x104,
    }
    return tee1_candidate(
        config=config,
        tee1_backup=tee1_backup,
        donor_preloader=donor_preloader,
        donor_atf=donor_atf,
    )


def ensure_bootchain(*, source: pathlib.Path, work: pathlib.Path) -> None:
    say(text="capturing device data from the RAM recovery")
    data = collect(work=work)
    table = mtd_table()
    say(text="reading boot0 from NAND")
    boot0_node = mtd_partition(name=BOOT0_NAME, size=BOOT0_SIZE, table=table)
    boot0 = read_nand(node=boot0_node, size=BOOT0_SIZE)
    say(text="reading the TEE1 backup from NAND")
    tee1_node = mtd_partition(name=TEE1_NAME, size=TEE1_SIZE, table=table)
    tee1_backup = read_nand(node=tee1_node, size=TEE1_SIZE)
    say(text="fetching donor firmware from the OTA")
    preloader, atf = load_donors(source=source)
    say(text="building the TEE1 bootchain candidate")
    tee1, manifest = build_tee1(
        boot0=boot0, data=data, donor_atf=atf,
        donor_preloader=preloader, tee1_backup=tee1_backup,
    )
    say(text=f"TEE1 built: {manifest['full_tee1_sha256'][:16]}…")
    image, md5 = prepare_write(tee1=tee1, work=work)
    write_tee1(image=image, image_md5=md5)
    say(text="TEE1 written and verified")


def extract_kernel(*, component: OtaComponent) -> bytes:
    ota = fetch_ota(md5=component.ota_md5, url=CDN_BASE + component.ota_path)
    with zipfile.ZipFile(file=ota) as archive:
        boot = archive.read("boot.img")
    kernel_field = struct.unpack_from("<I", boot, 8)[0]
    page = struct.unpack_from("<I", boot, 36)[0]
    if boot[page : page + 4] == MTK_MAGIC:
        kernel = boot[page + MTK_HEADER : page + kernel_field]
    else:
        kernel = boot[page : page + kernel_field]
    if len(kernel) != component.size:
        raise FatalError(message="the recovery kernel size does not match")
    if hashlib.sha256(kernel).hexdigest() != component.sha256:
        raise FatalError(message="the recovery kernel hash does not match")
    return kernel


def fastboot_value(*, name: str) -> str:
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        return getvar(name=name)
    return ""


def fetch_ota(*, md5: str, url: str) -> pathlib.Path:
    name = url.rsplit("/", maxsplit=1)[-1]
    target = CACHE / name
    if target.is_file() and file_digest(kind="md5", path=target) == md5:
        return target
    say(text=f"downloading {name}")
    part = CACHE / (name + ".part")
    request = urllib.request.Request(headers={"User-Agent": "firebreak"}, url=url)
    try:
        with urllib.request.urlopen(  # ruff: ignore[multiple-with-statements]
            timeout=OTA_TIMEOUT, url=request,
        ) as response:
            with part.open(mode="wb") as out:
                while chunk := response.read(1 << 20):
                    out.write(chunk)
    except (OSError, http.client.HTTPException) as error:
        part.unlink(missing_ok=True)
        raise FatalError(
            message=f"downloading the donor OTA failed: {error!r}"
        ) from error
    if file_digest(kind="md5", path=part) != md5:
        part.unlink()
        raise FatalError(message=f"{name} failed its integrity check")
    part.replace(target=target)
    return target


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


def load_donors(*, source: pathlib.Path) -> tuple[bytes, bytes]:
    profile = json.loads(
        (source / "assets" / "bootchain" / "profile.json").read_bytes(),
    )
    donor = profile["donor_ota"]
    ota = fetch_ota(md5=donor["ota_md5"], url=donor["url"])
    with zipfile.ZipFile(file=ota) as archive:
        names = frozenset(archive.namelist())
        preloader = ota_member(
            archive=archive,
            candidates=("images/preloader.img", "images/preloader.bin"),
            names=names,
        )
        atf = ota_member(
            archive=archive,
            candidates=("images/tz.img", "images/tee.img"),
            names=names,
        )
    return preloader, atf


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
    work = source.parent / "mt8167-work"
    work.mkdir(exist_ok=True, parents=True)
    current = passes[phase]
    kernel_step = next(s for s in current if isinstance(s, StageRamRecovery))
    stage_recovery(component=kernel_step.kernel, source=source, unlock=unlock)
    target_slot: str | None = None
    for step in current:
        if isinstance(step, EnsureBootchain):
            ensure_bootchain(source=source, work=work)
        elif isinstance(step, WriteRootAdbSlot):
            raise FatalError(message="WriteRootAdbSlot is not yet implemented")
        elif isinstance(step, ActivateSlot):
            if target_slot is None:
                raise FatalError(message="no slot was written")
            activate_slot(slot=target_slot, device_name=unlock.device.name)
        elif isinstance(step, PowerOff):
            power_off()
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


def ota_member(
    *,
    archive: zipfile.ZipFile,
    candidates: tuple[str, ...],
    names: frozenset[str],
) -> bytes:
    for candidate in candidates:
        if candidate in names:
            return archive.read(candidate)
    raise FatalError(
        message=f"the OTA has no member from {', '.join(candidates)}"
    )


def parse_bcb_status(*, status: str) -> tuple[int, int]:
    match = re.search(
        r"\bslot_a=([0-9a-fA-F]{2})\s+slot_b=([0-9a-fA-F]{2})\b", status,
    )
    if not match:
        raise FatalError(message=f"cannot parse BCB status: {status!r}")
    return int(match.group(1), 16), int(match.group(2), 16)


def power_off() -> None:
    say(text="syncing and powering off")
    adb_shell(command="sync")
    with contextlib.suppress(OSError, subprocess.TimeoutExpired, FatalError):
        adb_shell(command="poweroff -f || reboot -p", timeout=POWEROFF_TIMEOUT)
    deadline = time.monotonic() + DISCONNECT_TIMEOUT
    while time.monotonic() < deadline:
        try:
            if not adb_state():
                return
        except (OSError, subprocess.TimeoutExpired):
            return
        time.sleep(1)
    raise FatalError(message="the recovery still responds after poweroff")


def stage_recovery(
    *, component: OtaComponent, source: pathlib.Path, unlock: Unlock,
) -> None:
    say(text="fetching the recovery kernel")
    kernel = extract_kernel(component=component)
    ramdisk = (source / "assets" / "recovery" / RAMDISK).read_bytes()
    if hashlib.sha256(ramdisk).hexdigest() != RAMDISK_SHA:
        raise FatalError(message="the recovery ramdisk does not match")
    say(text="building the RAM recovery bundle")
    bundle = recovery_bundle(
        board=unlock.device.name, kernel=kernel, ramdisk=ramdisk,
        readonly=True, slot="a",
    )
    say(text="booting the RAM recovery over fastboot")
    fb = attach()
    fb.hand_off(board=unlock.device.name, payload=bundle)
    fb.close()
    say(text="waiting for the RAM recovery")
    run(arguments=["adb", "wait-for-recovery"], timeout=RECOVERY_TIMEOUT)


def unwritten() -> str:
    return "Nothing was written."
