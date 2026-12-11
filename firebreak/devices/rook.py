from __future__ import annotations

from firebreak.cache import Download
from firebreak.devices.authors import RORTIZ2
from firebreak.plugin import (
    BOOT0,
    Device,
    DeviceConfig,
    FastbootFlash,
    Feature,
    FireOs5,
    ForceFastboot,
    Reboot,
    Target,
    Unlock,
    Write,
    ZeroRpmb,
)
from firebreak.states import State
from firebreak.targets import FIREOS5, STOCK
from firebreak.updates import cdn_ota

BUILD = "690918120"
FIREOS = cdn_ota(
    path="2026/10/22/9313dd52-baa6-4a57-aaed-986f50deb2fb/update-kindle-rook-304.6.9.0_user_690918120.bin",
    sha256="616db16df6b1b8a94fa756e8aa970dd4f062c61d1d0d816c34807417f85cb5aa",
    verified=True,
)
ROOK = Device(
    fastboot_mode=(
        "Unplug the USB cable and the power cable. Plug the power cable back in"
        " while you hold all three buttons on top: volume up, volume down and"
        " mute. Let go when the screen shows FASTBOOT mode, then plug the USB"
        " cable back in."
    ),
    features=frozenset({Feature.BOOT0, Feature.RPMB}),
    full_restore=False,
    hides_updater=False,
    models=frozenset({"AEORK"}),
    name="rook",
    product="ROOK",
    thread="https://xdaforums.com/t/unlock-root-twrp-unbrick-amazon-echo-spot-2017-rook.4754878/",
    title="Echo Spot (1st Generation)",
    twrp_models=frozenset({"Echo Spot"}),
)
SOURCE = Download(
    browser=True,
    directory="rook-v2.0.0",
    mirror=True,
    name="amonet-rook-v2.0.0.zip",
    sha256="be856ba4c880fc2b8664d326d7b9cbe8e2f74d2cc82718cc4aa6a895c0e2418f",
    size=42696815,
    url="https://xdaforums.com/attachments/amonet-rook-v2-0-0-zip.6374234/",
)
AMONET_V2_0_0 = Unlock(
    author=RORTIZ2,
    device=ROOK,
    family="amonet",
    plan=(
        ZeroRpmb(expect=b"AMZN"),
        Write(image="bin/tz.img", label="write the TEE", target="tee2"),
        Write(image="bin/lk.bin", label="write the bootloader", target="lk"),
        Write(image="bin/rook-kaeru.bin", label="write kaeru", target="expdb"),
        Write(
            image="bin/tee-payload.bin", label="write the TEE payload", target="tee1"
        ),
        Write(
            image="bin/preloader.img",
            label="write the preloader",
            target=BOOT0,
            unrecoverable=True,
        ),
        ForceFastboot(target="MISC"),
        Reboot(),
        FastbootFlash(image="bin/twrp.img", label="write TWRP", target="recovery"),
        Reboot(into="recovery", label="reboot into recovery"),
    ),
    requires=frozenset({Feature.BOOT0, Feature.RPMB}),
    source=SOURCE,
    version="2.0.0",
)
VERSION = "5.5.6.9"
CONFIG = DeviceConfig(
    builds={VERSION: FIREOS},
    default_build=VERSION,
    default_target=FIREOS5,
    device=ROOK,
    fastbrick=AMONET_V2_0_0,
    fireos5_builds=frozenset({VERSION}),
    lk_values=frozenset({"d9a2246-20180702_202914", "c1c79aa-20220824_171625"}),
    targets=(
        Target(
            device=ROOK,
            goal=State.STOCK_BOOTED,
            installs=FireOs5(build=BUILD, package=FIREOS),
            name=STOCK,
            summary=f"Amazon's Fire OS {VERSION} ({BUILD}), which erases the whole"
            " Echo.",
            unlock=None,
        ),
        Target(
            device=ROOK,
            goal=State.ROOTED,
            installs=FireOs5(build=BUILD, package=FIREOS),
            name=FIREOS5,
            summary=f"root adb on Fire OS 5.5.6.9 ({BUILD}), installed over an"
            " older Fire OS 5 if need be, which keeps the Echo's setup; with"
            " --factory-reset, the Echo erased.",
            unlock=AMONET_V2_0_0,
        ),
    ),
)
