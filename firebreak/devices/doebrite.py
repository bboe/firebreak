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

DEVILY_RAW = (
    "https://raw.githubusercontent.com/Devily0204/echo-mt8167-installer/"
    "e9287a85cf7008b565fe2fa0f84de2a7ca52b7a7"
)
BLOCK4_BOOTSTRAP_PATCH = Download(
    name="block4_bootstrap_patch.bin",
    root="echo-mt8167",
    sha256="e04802b321e06f62320e04d3880b47bac63eb34c1a4bfb815b77ba958e249b15",
    size=9600,
    url=f"{DEVILY_RAW}/assets/bootchain/block4_bootstrap_patch.bin",
)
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
FIRMWARE_BRIDGE = Download(
    name="firmware_bridge.bin",
    root="echo-mt8167",
    sha256="350f7636646ab3795cb84670dcd81e55341fde76005f45ef983d3c7fb40e8350",
    size=4128,
    url=f"{DEVILY_RAW}/assets/bootchain/firmware_bridge.bin",
)
LK_BUILD = "6f7225e-20230406_233331"
MANIFEST = Download(
    name="manifest.json",
    root="echo-mt8167",
    sha256="d58ce12d69ecf8d66b0628b7b650ae3573bc4b7df0d4680345aa8c9451fc2ff6",
    size=1805,
    url=f"{DEVILY_RAW}/assets/root-adb/manifest.json",
)
PROFILE = Download(
    name="profile.json",
    root="echo-mt8167",
    sha256="ec81c313f3d108e40735bfeb38a40f0c3037b3e0ccf098558d95996f3194c045",
    size=9518,
    url=f"{DEVILY_RAW}/assets/bootchain/profile.json",
)
RECOVERY_KERNEL = OtaComponent(
    name="doebrite-recovery-kernel",
    ota_md5="e616bd27c83013bf650e4140699989bb",
    ota_path="2026/9/29/cf236fe0-789b-49b9-942f-89279359873b/update-kindle-doebrite-NS65741_user_8149_0013222532484.bin",
    sha256="9feec449569221dd7830ecc4b60b7bd0024730a1e29aac5f2405b6136a3ca9ef",
    size=6184759,
)
SLOT_ENTRY = Download(
    name="slot-entry.bin",
    root="echo-mt8167",
    sha256="16e13fcb79d43b941d1d1fcee87b6f2c23c5e7f673fd3021c80dc024ac65c299",
    size=1266,
    url=f"{DEVILY_RAW}/assets/root-adb/slot-entry.bin",
)
BLOBS = {
    "bootchain/block4_bootstrap_patch.bin": BLOCK4_BOOTSTRAP_PATCH,
    "bootchain/firmware_bridge.bin": FIRMWARE_BRIDGE,
    "bootchain/profile.json": PROFILE,
    "root-adb/manifest.json": MANIFEST,
    "root-adb/slot-entry.bin": SLOT_ENTRY,
}
ECHO_MT8167_V1_0_3 = Unlock(
    authors=(DEVILY0204,),
    device=DOEBRITE,
    family="echo-mt8167",
    files=BLOBS,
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
