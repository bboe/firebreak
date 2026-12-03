from __future__ import annotations

import subprocess
import time
from typing import TYPE_CHECKING

from firebreak.cache import CACHE
from firebreak.devices import BISCUIT, FASTBRICKS
from firebreak.entry import noticed
from firebreak.host import getvar, in_fastboot, run
from firebreak.ui import PROGRESS, FatalError, passed, say
from firebreak.unlock import check_product, current_device, fastbrick_payload

if TYPE_CHECKING:
    import pathlib

PATCHES = (
    (0x6CB1288, "3d487844fff7ecfa", "05f6211002e000bf"),
    (0x6CB75E3, b"A3S5BH2HU6VAYF".hex(), b"XXXXXXXXXXXXXX".hex()),
)


def device_type() -> None:
    PROGRESS.steps = None
    if not in_fastboot():
        raise FatalError(
            message="this needs the Echo in its fastboot: run `firebreak"
            " fastboot` first"
        )
    noticed()
    if current_device() != BISCUIT:
        raise FatalError(message="this works only on an Echo Dot (2nd Generation)")
    check_product()
    little_kernel = getvar(name="lk_build_desc", strict=True)
    amonet, image, release = fastbrick_payload(
        little_kernel=little_kernel, unlock=FASTBRICKS[BISCUIT]
    )
    if image != "bin/fastbrick.img" or release != "amonet-biscuit-v2.0.1":
        raise FatalError(
            message=f"no probe for the bootloader {little_kernel}; it needs one"
            " that takes v2.0.1's default fastbrick.img"
        )
    probe = patched(image=amonet / image)
    PROGRESS.begin(estimate=10, label="reading device_type_id")
    for attempt in range(10):
        if attempt:
            time.sleep(2)
        arguments = ["fastboot", "-S", "256M", "flash", "brick", probe]
        try:
            output = run(arguments=arguments, timeout=30).stdout
        except subprocess.TimeoutExpired:
            raise FatalError(
                message="the probe ran past its check, which it never should;"
                " power cycle the Echo and report this"
            ) from None
        for line in output.splitlines():
            if "remote: 'Actual " in line:
                PROGRESS.end()
                value = line.split("remote: 'Actual ", 1)[1].rstrip("')")
                passed(message=f"device_type_id: {value}")
                return
            if "Device mismatch" in line:
                PROGRESS.end()
                say(text="IDME holds no device_type_id")
                return
    raise FatalError(
        message=f"the probe did not start on the bootloader {little_kernel}"
    )


def patched(*, image: pathlib.Path) -> pathlib.Path:
    data = bytearray(image.read_bytes())
    for offset, old, new in PATCHES:
        size = len(old) // 2
        if data[offset : offset + size].hex() != old:
            raise FatalError(message=f"{image.name} is not the one the probe patches")
        data[offset : offset + size] = bytes.fromhex(new)
    probe = CACHE / "fastbrick-probe.img"
    probe.write_bytes(data)
    return probe
