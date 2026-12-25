from __future__ import annotations

from firebreak.devices.authors import DEVILY0204
from firebreak.devices.doebrite import SOURCE
from firebreak.plugin import (
    ActivateSlot,
    Device,
    DeviceConfig,
    EnsureBootchain,
    Feature,
    OtaComponent,
    PowerOff,
    RootInPlace,
    StageRamRecovery,
    Target,
    Unlock,
    WriteRootAdbSlot,
)
from firebreak.states import State
from firebreak.targets import FIREOS6

FASTBOOT_MODE = (
    "Unplug the Echo Dot's power adapter, with the soldered USB cable already"
    " connected to the computer. Press and hold the action button, the dot on"
    " top, and keep holding while you plug the power adapter back in, until the"
    " computer sees it in fastboot."
)
LK_BUILD = "6f7225e-20230407_002912"
DONOR_OTA = (
    "9706cd977e5ea2ca8a021c3cadb620ce/"
    "update-kindle-crumpet-NS6548_user_3252_0005805749380.bin"
)
DONOR_OTA_MD5 = "51fd9be15b07b0dbba8e432e7800ffbb"
RECOVERY_KERNEL = OtaComponent(
    name="crumpet-recovery-kernel",
    ota_md5=DONOR_OTA_MD5,
    ota_path=DONOR_OTA,
    sha256="bb94b3db6164b1154a4be2ac1576850df2a27f7e4938ad4a9608207a5b540179",
    size=6607975,
)
DONOR_PRELOADER = OtaComponent(
    name="crumpet-donor-preloader",
    ota_md5=DONOR_OTA_MD5,
    ota_path=DONOR_OTA,
    sha256="a5b30bff5dc20e7f426e45197b77f175a6d986ecb9329c6e96767b21a04cd2a5",
    size=184320,
)
DONOR_ATF = OtaComponent(
    name="crumpet-donor-atf",
    ota_md5=DONOR_OTA_MD5,
    ota_path=DONOR_OTA,
    sha256="7a67d27a1daf5738d0ebeae3c2b9eb9646381f65936b13af8cbeb2f8ff0cd039",
    size=59392,
)
CRUMPET = Device(
    fastboot_mode=FASTBOOT_MODE,
    features=frozenset({Feature.NAND}),
    full_restore=False,
    hardware_code=0x8167,
    hides_updater=False,
    models=frozenset({"AEOCP"}),
    name="crumpet",
    product="OKAYCRUMPET",
    thread="https://github.com/Devily0204/echo-mt8167-installer",
    title="Echo Dot (3rd Generation) Refresh",
)
ECHO_MT8167_V1_0_3 = Unlock(
    authors=(DEVILY0204,),
    device=CRUMPET,
    family="echo-mt8167",
    little_kernel=LK_BUILD,
    plan=(
        StageRamRecovery(kernel=RECOVERY_KERNEL),
        EnsureBootchain(label="write the donor preloader and patch TEE1"),
        WriteRootAdbSlot(),
        ActivateSlot(),
        PowerOff(),
    ),
    requires=frozenset({Feature.NAND}),
    source=SOURCE,
    version="1.0.3",
)
CONFIG = DeviceConfig(
    default_target=FIREOS6,
    device=CRUMPET,
    lk_values=frozenset({LK_BUILD}),
    nand_unlock=ECHO_MT8167_V1_0_3,
    targets=(
        Target(
            device=CRUMPET,
            goal=State.ROOTED,
            installs=RootInPlace(),
            name=FIREOS6,
            summary="root adb on the Fire OS 6 this Echo already runs, written into"
            " its unused boot slot and left to boot. Its system and its data are"
            " untouched, and firebreak writes nothing it has not read back.",
            unlock=ECHO_MT8167_V1_0_3,
        ),
    ),
)
