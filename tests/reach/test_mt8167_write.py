from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING
from unittest import mock

import pytest

from firebreak.formats.mt8167.bootchain import TEE1_SIZE
from firebreak.reach import mt8167_write as mw
from firebreak.ui import FatalError

if TYPE_CHECKING:
    import pathlib

BLOCK = mw.BLOCK
BOOT0_NODE = "/dev/mtd/mtd0"
PROC_MTD = (
    "dev:    size   erasesize  name\n"
    'mtd0: 00040000 00040000 "brhgptpl_0"\n'
    'mtd12: 00500000 00040000 "tee1"\n'
    'mtd13: 00f40000 00040000 "boot_a"\n'
)
TEE1_NODE = "/dev/mtd/mtd12"


def _make_shell(
    *,
    flush: str = mw.FLUSH_OK,
    read_sha: str = "",
) -> mock.MagicMock:
    dispatch = {
        "cat /proc/mtd": PROC_MTD,
        "drop_caches": flush,
    }

    def _shell(*, command: str, timeout: float = 300) -> str:  # ruff: ignore[unused-function-argument]
        for key, value in dispatch.items():
            if key in command:
                return value
        if "sha256sum" in command:
            return f"{read_sha}  file"
        if "read" in command:
            return ""
        if "write" in command:
            return ""
        return "recovery"

    return mock.MagicMock(side_effect=_shell)


def _patch_infra(
    monkeypatch: pytest.MonkeyPatch,
    *,
    read_sha: str = "",
) -> None:
    shell = _make_shell(read_sha=read_sha)
    monkeypatch.setattr(mw, "adb_shell", shell)
    monkeypatch.setattr(mw, "recovery_gate", lambda: None)
    monkeypatch.setattr(mw, "mtd_table", lambda: PROC_MTD)
    monkeypatch.setattr(
        mw,
        "run",
        lambda **_: mock.MagicMock(returncode=0, stdout=""),
    )


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_find_tee1() -> None:
    node = mw.find_tee1(table=PROC_MTD)
    assert node == TEE1_NODE


def test_find_tee1_missing() -> None:
    table = 'mtd0: 00040000 00040000 "brhgptpl_0"\n'
    with pytest.raises(FatalError, match="unexpected MTD"):
        mw.find_tee1(table=table)


def test_flush_caches_fail(monkeypatch: pytest.MonkeyPatch) -> None:
    shell = _make_shell(flush="error")
    monkeypatch.setattr(mw, "adb_shell", shell)
    with pytest.raises(FatalError, match="cache flush"):
        mw.flush_caches()


def test_flush_caches_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    shell = _make_shell()
    monkeypatch.setattr(mw, "adb_shell", shell)
    mw.flush_caches()


def test_nand_read_sha256_bad_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shell = _make_shell(read_sha="short")
    monkeypatch.setattr(mw, "adb_shell", shell)
    with pytest.raises(FatalError, match="could not be parsed"):
        mw.nand_read_sha256(helper=mw.MTD_HELPER, node=TEE1_NODE, offset=0, size=BLOCK)


def test_nand_read_sha256_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    want = _sha(b"\x00" * BLOCK)
    shell = _make_shell(read_sha=want)
    monkeypatch.setattr(mw, "adb_shell", shell)
    got = mw.nand_read_sha256(
        helper=mw.MTD_HELPER, node=TEE1_NODE, offset=0, size=BLOCK
    )
    assert got == want


def test_nand_write_blocks_bad_alignment(
    tmp_path: pathlib.Path,
) -> None:
    local = tmp_path / "tee1.img"
    local.write_bytes(b"\x00")
    with pytest.raises(FatalError, match="not a multiple"):
        mw.nand_write_blocks(
            data=b"\x00",
            helper=mw.MTD_HELPER,
            local=local,
            name="tee1",
            node=TEE1_NODE,
        )


def test_nand_write_blocks_readback_mismatch(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
) -> None:
    data = b"\xaa" * BLOCK
    bad_sha = _sha(b"\x00" * BLOCK)
    monkeypatch.setattr(
        mw,
        "nand_read_sha256",
        lambda **_: bad_sha,
    )
    monkeypatch.setattr(mw, "adb_shell", lambda **_: "")
    monkeypatch.setattr(
        mw,
        "run",
        lambda **_: mock.MagicMock(returncode=0, stdout=""),
    )
    local = tmp_path / "tee1.img"
    local.write_bytes(data)
    with pytest.raises(FatalError, match="readback mismatch"):
        mw.nand_write_blocks(
            data=data,
            helper=mw.MTD_HELPER,
            local=local,
            name="tee1",
            node=TEE1_NODE,
        )


def test_nand_write_blocks_skips_matching(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
) -> None:
    data = b"\x00" * BLOCK
    want = _sha(data)
    shell = _make_shell(read_sha=want)
    monkeypatch.setattr(mw, "adb_shell", shell)
    monkeypatch.setattr(
        mw,
        "run",
        lambda **_: mock.MagicMock(returncode=0, stdout=""),
    )
    local = tmp_path / "tee1.img"
    local.write_bytes(data)
    mw.nand_write_blocks(
        data=data,
        helper=mw.MTD_HELPER,
        local=local,
        name="tee1",
        node=TEE1_NODE,
    )
    for call in shell.call_args_list:
        assert "write" not in call.kwargs.get("command", "")


def test_nand_write_blocks_writes_changed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
) -> None:
    data = b"\xaa" * BLOCK
    want = _sha(data)
    wrote = []

    def _shell(*, command: str, timeout: float = 300) -> str:  # ruff: ignore[unused-function-argument]
        if "sha256sum" in command:
            return f"{want}  file"
        if "write" in command:
            wrote.append(command)
            return ""
        if "read" in command:
            return ""
        return ""

    shell = mock.MagicMock(side_effect=_shell)
    monkeypatch.setattr(mw, "adb_shell", shell)
    monkeypatch.setattr(
        mw,
        "run",
        lambda **_: mock.MagicMock(returncode=0, stdout=""),
    )
    mismatch_sha = _sha(b"\x00" * BLOCK)
    calls = [0]

    def _patched_read(**_: object) -> str:
        calls[0] += 1
        if calls[0] == 1:
            return mismatch_sha
        return want

    monkeypatch.setattr(mw, "nand_read_sha256", _patched_read)
    local = tmp_path / "tee1.img"
    local.write_bytes(data)
    mw.nand_write_blocks(
        data=data,
        helper=mw.MTD_HELPER,
        local=local,
        name="tee1",
        node=TEE1_NODE,
    )
    assert len(wrote) == 1


def test_prepare_write(tmp_path: pathlib.Path) -> None:
    tee1 = bytes(TEE1_SIZE)
    boot0 = bytes(mw.BOOT0_SIZE)
    tee1_path, tee1_sha, boot0_path, boot0_sha = mw.prepare_write(
        boot0=boot0,
        tee1=tee1,
        work=tmp_path,
    )
    assert tee1_path.exists()
    assert tee1_path.read_bytes() == tee1
    assert tee1_sha == _sha(tee1)
    assert boot0_path.exists()
    assert boot0_path.read_bytes() == boot0
    assert boot0_sha == _sha(boot0)


def test_prepare_write_wrong_boot0_size(tmp_path: pathlib.Path) -> None:
    with pytest.raises(FatalError, match="wrong size"):
        mw.prepare_write(boot0=b"short", tee1=bytes(TEE1_SIZE), work=tmp_path)


def test_prepare_write_wrong_tee1_size(tmp_path: pathlib.Path) -> None:
    with pytest.raises(FatalError, match="wrong size"):
        mw.prepare_write(boot0=bytes(mw.BOOT0_SIZE), tee1=b"short", work=tmp_path)


def test_push_file_all_retries_fail(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
) -> None:
    image = tmp_path / "tee1.img"
    image.write_bytes(b"\x00" * 64)
    monkeypatch.setattr(
        mw,
        "run",
        lambda **_: mock.MagicMock(returncode=1, stdout="fail"),
    )
    monkeypatch.setattr(mw, "adb_shell", lambda **_: "")
    with pytest.raises(FatalError, match="did not reach"):
        mw.push_file(label="tee1", local=image, remote="/tmp/tee1.img")


def test_push_file_ok(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
) -> None:
    image = tmp_path / "tee1.img"
    image.write_bytes(b"\x00" * 64)
    monkeypatch.setattr(
        mw,
        "run",
        lambda **_: mock.MagicMock(returncode=0, stdout=""),
    )
    mw.push_file(label="tee1", local=image, remote="/tmp/tee1.img")


def test_save_backup(tmp_path: pathlib.Path) -> None:
    data = b"\xab" * 128
    path = mw.save_backup(data=data, name="tee1", work=tmp_path)
    assert path == tmp_path / "tee1-backup.bin"
    assert path.read_bytes() == data


def test_verify_full_match(monkeypatch: pytest.MonkeyPatch) -> None:
    data = b"\x00" * BLOCK
    want = _sha(data)
    monkeypatch.setattr(mw, "nand_read_sha256", lambda **_: want)
    mw.verify_full(
        helper=mw.MTD_HELPER,
        name="tee1",
        node=TEE1_NODE,
        sha256=want,
        size=len(data),
    )


def test_verify_full_mismatch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mw, "nand_read_sha256", lambda **_: "bad")
    with pytest.raises(FatalError, match="read-back mismatch"):
        mw.verify_full(
            helper=mw.MTD_HELPER,
            name="tee1",
            node=TEE1_NODE,
            sha256="good",
            size=BLOCK,
        )


def test_write_bootchain_end_to_end(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
) -> None:
    tee1 = bytes(TEE1_SIZE)
    boot0 = bytes(mw.BOOT0_SIZE)
    block_sha = _sha(b"\x00" * BLOCK)
    _patch_infra(monkeypatch)

    def _smart_read(**_: object) -> str:
        return block_sha

    monkeypatch.setattr(mw, "nand_read_sha256", _smart_read)
    monkeypatch.setattr(
        mw,
        "verify_full",
        lambda **_: None,
    )
    progress = mock.MagicMock()
    monkeypatch.setattr(mw, "PROGRESS", progress)
    tee1_path = tmp_path / "tee1.img"
    tee1_path.write_bytes(tee1)
    boot0_path = tmp_path / "boot0.img"
    boot0_path.write_bytes(boot0)
    mw.write_bootchain(
        boot0_path=boot0_path,
        boot0_sha=_sha(boot0),
        tee1_path=tee1_path,
        tee1_sha=_sha(tee1),
    )
    progress.begin.assert_called_once()
    progress.end.assert_called_once()
