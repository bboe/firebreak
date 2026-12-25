from __future__ import annotations

from firebreak.cache import Download
from firebreak.devices.authors import DEVILY0204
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
DOEBRITE = Device(
    fastboot_mode=FASTBOOT_MODE,
    features=frozenset({Feature.NAND, Feature.SCREEN}),
    full_restore=False,
    hardware_code=0x8167,
    hides_updater=False,
    models=frozenset({"AEODB"}),
    name="doebrite",
    product="OKAYDOEBRITE",
    thread="https://github.com/Devily0204/echo-mt8167-installer",
    title="Echo Dot with Clock (3rd Generation)",
)
LK_BUILD = "6f7225e-20230406_233331"
RECOVERY_KERNEL = OtaComponent(
    name="doebrite-recovery-kernel",
    ota_md5="e616bd27c83013bf650e4140699989bb",
    ota_path="2026/9/29/cf236fe0-789b-49b9-942f-89279359873b/update-kindle-doebrite-NS65741_user_8149_0013222532484.bin",
    sha256="9feec449569221dd7830ecc4b60b7bd0024730a1e29aac5f2405b6136a3ca9ef",
    size=6184759,
)
SOURCE = Download(
    directory="echo-mt8167-installer-v1.0.3",
    name="echo-mt8167-installer.zip",
    root="",
    sha256="b2db66150f107bfcbbd8d3f60871a516fb8a10c233f959eeb6a2b59cd798d39b",
    size=5322457,
    url="https://github.com/Devily0204/echo-mt8167-installer/releases/download/v1.0.3/echo-mt8167-installer.zip",
)
ECHO_MT8167_V1_0_3 = Unlock(
    authors=(DEVILY0204,),
    device=DOEBRITE,
    family="echo-mt8167",
    little_kernel=LK_BUILD,
    plan=(
        StageRamRecovery(kernel=RECOVERY_KERNEL),
        EnsureBootchain(label="expand the boot slots to 64 MiB and repair the BCB"),
        PowerOff(label="power off to re-enter fastboot with the expanded slots"),
        StageRamRecovery(kernel=RECOVERY_KERNEL),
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
    device=DOEBRITE,
    lk_values=frozenset({LK_BUILD}),
    nand_unlock=ECHO_MT8167_V1_0_3,
    targets=(
        Target(
            device=DOEBRITE,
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
