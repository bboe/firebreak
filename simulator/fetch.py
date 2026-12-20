"""Download what `dot.py create` reads for a device before firebreak runs, or
keep what a run downloaded into the simulator's cache.

python3 simulator/fetch.py biscuit|cronos|cupcake|donut|radar|rook|sapphire
python3 simulator/fetch.py --keep
"""

from __future__ import annotations

import gc
import os
import pathlib
import shutil
import sys

import firebreak.devices  # ruff: ignore[unused-import]
from firebreak.cache import CACHE, Download, fetch

NEEDS = {
    "biscuit": (
        "amonet-biscuit-v1.1.0.zip",
        "amonet-biscuit-v2.0.0.zip",
        "twrp-3.7.0_9-bboe2-biscuit.img",
    ),
    "cronos": ("amonet-cronos-v2.0.2.zip",),
    "cupcake": ("kamakiri-cupcake-v1.0.0.zip",),
    "donut": ("kamakiri-donut-v1.0.0.zip",),
    "radar": ("amonet-radar-v1.0.1.zip",),
    "rook": ("amonet-rook-v2.0.0.zip",),
    "sapphire": ("kamakiri-sapphire-v1.0.0.zip",),
}
SIM_CACHE = (
    pathlib.Path(
        os.environ.get("FIREBREAK_SIM_CACHE")
        or pathlib.Path.home() / ".cache" / "firebreak-sim-cache"
    )
    / "firebreak"
)


def main() -> int:
    CACHE.mkdir(exist_ok=True, parents=True)
    known = {item.name: item for item in gc.get_objects() if isinstance(item, Download)}
    if sys.argv[1] == "--keep":
        for name in sorted(known):
            ran = SIM_CACHE / name
            if ran.is_file() and not (CACHE / name).exists():
                print(shutil.copy2(ran, CACHE / name))
        return 0
    for name in NEEDS[sys.argv[1]]:
        print(fetch(download=known[name]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
