from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

from firebreak.formats.mt8167.bootchain import BLOCK as BOOTCHAIN_BLOCK
from firebreak.formats.mt8167.bootchain import TEE1_SIZE
from firebreak.formats.mt8167.firmware import mtd_partition
from firebreak.reach.host import DOT_TEMPORARY_DIRECTORY, adb_shell, last_line, run
from firebreak.reach.mt8167_data import BOOT0_SIZE, mtd_table, recovery_gate
from firebreak.ui import PROGRESS, FatalError, say, title

if TYPE_CHECKING:
    import pathlib

BLOCK = BOOTCHAIN_BLOCK
BOOT0_NAME = "brhgptpl_0"
FLUSH_OK = "flushed"
MTD_HELPER = "/sbin/crumpet-bootchain"
PUSH_TRIES = 3
READ_BACK_TIMEOUT = 120
SHA256_LENGTH = 64
TEE1_NAME = "tee1"
TEE1_WRITE_ORDER = (11, 4, 3, 2, 1, 0)
WRITE_TIMEOUT = 180


def find_tee1(*, table: str) -> str:
    return mtd_partition(name=TEE1_NAME, size=TEE1_SIZE, table=table)


def flush_caches() -> None:
    said = adb_shell(
        command=f"sync && echo 3 > /proc/sys/vm/drop_caches && echo {FLUSH_OK}",
        timeout=60,
    )
    if last_line(said=said) != FLUSH_OK:
        raise FatalError(message="cache flush did not confirm; do not reboot")


def nand_read_sha256(*, helper: str, node: str, offset: int, size: int) -> str:
    remote_rb = str(DOT_TEMPORARY_DIRECTORY / "rb.bin")
    adb_shell(
        command=f"{helper} read {node} {offset} {size} {remote_rb}",
        timeout=READ_BACK_TIMEOUT,
    )
    said = adb_shell(command=f"sha256sum {remote_rb}", timeout=READ_BACK_TIMEOUT)
    parts = said.split()
    if parts and len(parts[0]) == SHA256_LENGTH:
        return parts[0]
    raise FatalError(
        message=f"readback hash of {node} at 0x{offset:x} could not be parsed"
    )


def nand_write_blocks(  # ruff: ignore[too-many-arguments]
    *,
    block_order: tuple[int, ...] | None = None,
    data: bytes,
    helper: str,
    local: pathlib.Path,
    name: str,
    node: str,
) -> None:
    if len(data) % BLOCK != 0:
        raise FatalError(message=f"{name} size is not a multiple of {BLOCK:#x}")
    n_blocks = len(data) // BLOCK
    if block_order is None:
        block_order = tuple(range(n_blocks))
    if sorted(block_order) != list(range(n_blocks)):
        raise FatalError(message=f"{name} block order does not cover all blocks")
    remote_blk = str(DOT_TEMPORARY_DIRECTORY / "block.bin")
    for index in block_order:
        offset = index * BLOCK
        block = data[offset : offset + BLOCK]
        want = hashlib.sha256(block).hexdigest()
        try:
            got = nand_read_sha256(helper=helper, node=node, offset=offset, size=BLOCK)
            if got == want:
                continue
        except (FatalError, OSError):
            pass
        block_path = local.parent / f"{name}-block.bin"
        block_path.write_bytes(block)
        push_file(label=name, local=block_path, remote=remote_blk)
        adb_shell(
            command=f"{helper} write {node} {offset} {remote_blk}",
            timeout=WRITE_TIMEOUT,
        )
        got = nand_read_sha256(helper=helper, node=node, offset=offset, size=BLOCK)
        if got != want:
            raise FatalError(
                message=f"{name} readback mismatch at 0x{offset:x}; do not reboot"
            )


def prepare_write(
    *,
    boot0: bytes,
    tee1: bytes,
    work: pathlib.Path,
) -> tuple[pathlib.Path, str, pathlib.Path, str]:
    if len(tee1) != TEE1_SIZE:
        raise FatalError(message="TEE1 candidate has wrong size")
    if len(boot0) != BOOT0_SIZE:
        raise FatalError(message="preloader candidate has wrong size")
    tee1_path = work / f"{TEE1_NAME}-candidate.img"
    tee1_path.write_bytes(tee1)
    tee1_sha = hashlib.sha256(tee1).hexdigest()
    boot0_path = work / f"{BOOT0_NAME}-candidate.img"
    boot0_path.write_bytes(boot0)
    boot0_sha = hashlib.sha256(boot0).hexdigest()
    return tee1_path, tee1_sha, boot0_path, boot0_sha


def push_file(*, label: str, local: pathlib.Path, remote: str) -> None:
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
        message=f"the {label} image did not reach the {title()} after"
        f" {PUSH_TRIES} tries; nothing was written"
    )


def save_backup(*, data: bytes, name: str, work: pathlib.Path) -> pathlib.Path:
    path = work / f"{name}-backup.bin"
    path.write_bytes(data)
    return path


def verify_full(
    *,
    helper: str,
    name: str,
    node: str,
    sha256: str,
    size: int,
) -> None:
    got = nand_read_sha256(helper=helper, node=node, offset=0, size=size)
    if got != sha256:
        raise FatalError(
            message=f"{name} full read-back mismatch: got {got},"
            f" expected {sha256}; do not reboot"
        )


def write_bootchain(
    *,
    boot0_path: pathlib.Path,
    boot0_sha: str,
    tee1_path: pathlib.Path,
    tee1_sha: str,
) -> None:
    recovery_gate()
    table = mtd_table()
    tee1_node = find_tee1(table=table)
    boot0_node = mtd_partition(name=BOOT0_NAME, size=BOOT0_SIZE, table=table)
    tee1_data = tee1_path.read_bytes()
    boot0_data = boot0_path.read_bytes()
    n_tee1 = len(tee1_data) // BLOCK
    tee1_order = TEE1_WRITE_ORDER + tuple(
        i for i in range(n_tee1) if i not in TEE1_WRITE_ORDER
    )
    PROGRESS.begin(estimate=40, label="writing bootchain")
    say(text=f"writing {TEE1_NAME} ({n_tee1} blocks)")
    nand_write_blocks(
        block_order=tee1_order,
        data=tee1_data,
        helper=MTD_HELPER,
        local=tee1_path,
        name=TEE1_NAME,
        node=tee1_node,
    )
    say(text=f"writing {BOOT0_NAME}")
    nand_write_blocks(
        data=boot0_data,
        helper=MTD_HELPER,
        local=boot0_path,
        name=BOOT0_NAME,
        node=boot0_node,
    )
    flush_caches()
    say(text="verifying full bootchain readback")
    verify_full(
        helper=MTD_HELPER,
        name=TEE1_NAME,
        node=tee1_node,
        sha256=tee1_sha,
        size=len(tee1_data),
    )
    verify_full(
        helper=MTD_HELPER,
        name=BOOT0_NAME,
        node=boot0_node,
        sha256=boot0_sha,
        size=len(boot0_data),
    )
    PROGRESS.end()
