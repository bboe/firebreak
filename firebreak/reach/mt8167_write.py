from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

from firebreak.formats.mt8167.bootchain import TEE1_SIZE
from firebreak.formats.mt8167.firmware import mtd_partition
from firebreak.reach.host import DOT_TEMPORARY_DIRECTORY, adb_shell, last_line, run
from firebreak.reach.mt8167_data import mtd_table, recovery_gate
from firebreak.ui import PROGRESS, FatalError, title

if TYPE_CHECKING:
    import pathlib

ERASE_OK = "erased"
ERASE_SIZE = 0x40000
FLUSH_OK = "flushed"
MD5_LENGTH = 32
PUSH_TRIES = 3
READ_BACK_TIMEOUT = 120
TEE1_NAME = "tee1"
VERIFY_OK = "verified"
WRITE_OK = "written"
WRITE_TIMEOUT = 180


def find_tee1(*, table: str) -> str:
    return mtd_partition(name=TEE1_NAME, size=TEE1_SIZE, table=table)


def erase_tee1(*, node: str) -> None:
    said = adb_shell(
        command=f"flash_eraseall {node} && echo {ERASE_OK}",
        timeout=WRITE_TIMEOUT,
    )
    if last_line(said=said) != ERASE_OK:
        raise FatalError(
            message=f"NAND erase of {TEE1_NAME} did not confirm;"
            " nothing was written"
        )


def push_image(
    *, local: pathlib.Path, remote: str,
) -> None:
    for attempt in range(PUSH_TRIES):
        pushed = run(
            arguments=["adb", "push", str(local), remote],
            timeout=WRITE_TIMEOUT,
        )
        if pushed.returncode == 0:
            return
        if attempt + 1 < PUSH_TRIES:
            adb_shell(command="true", timeout=30)
    raise FatalError(
        message=f"the TEE1 image did not reach the {title()} after"
        f" {PUSH_TRIES} tries; nothing was written"
    )


def nand_write(*, node: str, remote: str) -> None:
    said = adb_shell(
        command=(
            f"nandwrite -p {node} {remote}"
            f" && rm -f {remote}"
            f" && echo {WRITE_OK}"
        ),
        timeout=WRITE_TIMEOUT,
    )
    if last_line(said=said) != WRITE_OK:
        raise FatalError(
            message=f"nandwrite to {TEE1_NAME} did not confirm;"
            " do not reboot"
        )


def read_back_md5(*, node: str, size: int) -> str:
    said = adb_shell(
        command=(
            f"nanddump -l {size} {node}"
            f" | dd bs=1 count={size} 2>/dev/null"
            f" | md5sum"
        ),
        timeout=READ_BACK_TIMEOUT,
    )
    line = last_line(said=said)
    parts = line.split()
    if parts and len(parts[0]) == MD5_LENGTH:
        return parts[0]
    raise FatalError(
        message=f"{TEE1_NAME} could not be read back after write;"
        " do not reboot"
    )


def flush_caches() -> None:
    said = adb_shell(
        command="sync && echo 3 > /proc/sys/vm/drop_caches"
        f" && echo {FLUSH_OK}",
        timeout=60,
    )
    if last_line(said=said) != FLUSH_OK:
        raise FatalError(
            message="cache flush did not confirm; do not reboot"
        )


def verify_tee1(*, got: str, want: str) -> None:
    if got != want:
        raise FatalError(
            message=f"{TEE1_NAME} read-back mismatch: got {got},"
            f" expected {want}; do not reboot"
        )


def write_tee1(
    *,
    image: pathlib.Path,
    image_md5: str,
) -> None:
    recovery_gate()
    table = mtd_table()
    node = find_tee1(table=table)
    remote = str(DOT_TEMPORARY_DIRECTORY / f"{TEE1_NAME}.img")
    PROGRESS.begin(estimate=30, label=f"writing {TEE1_NAME}")
    push_image(local=image, remote=remote)
    erase_tee1(node=node)
    nand_write(node=node, remote=remote)
    flush_caches()
    got = read_back_md5(node=node, size=TEE1_SIZE)
    verify_tee1(got=got, want=image_md5)
    PROGRESS.end()


def prepare_write(
    *, tee1: bytes, work: pathlib.Path,
) -> tuple[pathlib.Path, str]:
    if len(tee1) != TEE1_SIZE:
        raise FatalError(message="TEE1 candidate has wrong size")
    path = work / f"{TEE1_NAME}-candidate.img"
    path.write_bytes(tee1)
    md5 = hashlib.md5(tee1, usedforsecurity=False).hexdigest()
    return path, md5
