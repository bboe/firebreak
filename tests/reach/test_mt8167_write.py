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

PROC_MTD = (
    "dev:    size   erasesize  name\n"
    'mtd0:  00040000 00040000 "brhgptpl_0"\n'
    'mtd12: 00500000 00040000 "tee1"\n'
    'mtd13: 00f40000 00040000 "boot_a"\n'
)
TEE1_NODE = "/dev/mtd/mtd12"


def _make_shell(
    *,
    erase: str = mw.ERASE_OK,
    flush: str = mw.FLUSH_OK,
    md5: str = "",
    write: str = mw.WRITE_OK,
) -> mock.MagicMock:
    dispatch = {
        "cat /proc/mtd": PROC_MTD,
        "drop_caches": flush,
        "flash_eraseall": erase,
        "nanddump": f"{md5}  -",
        "nandwrite": write,
    }

    def _shell(*, command: str, timeout: float = 300) -> str:  # ruff: ignore[unused-function-argument]
        for key, value in dispatch.items():
            if key in command:
                return value
        return "recovery"

    return mock.MagicMock(side_effect=_shell)


def _md5(data: bytes) -> str:
    return hashlib.md5(data, usedforsecurity=False).hexdigest()


def _patch_infra(
    monkeypatch: pytest.MonkeyPatch,
    *,
    md5: str = "",
) -> None:
    shell = _make_shell(md5=md5)
    monkeypatch.setattr(mw, "adb_shell", shell)
    monkeypatch.setattr(mw, "recovery_gate", lambda: None)
    monkeypatch.setattr(mw, "mtd_table", lambda: PROC_MTD)
    monkeypatch.setattr(
        mw,
        "run",
        lambda **_: mock.MagicMock(returncode=0, stdout=""),
    )


def test_erase_tee1_fail(monkeypatch: pytest.MonkeyPatch) -> None:
    shell = _make_shell(erase="FAIL")
    monkeypatch.setattr(mw, "adb_shell", shell)
    with pytest.raises(FatalError, match="NAND erase"):
        mw.erase_tee1(node=TEE1_NODE)


def test_erase_tee1_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    shell = _make_shell()
    monkeypatch.setattr(mw, "adb_shell", shell)
    mw.erase_tee1(node=TEE1_NODE)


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


def test_nand_write_fail(monkeypatch: pytest.MonkeyPatch) -> None:
    shell = _make_shell(write="error: write failed")
    monkeypatch.setattr(mw, "adb_shell", shell)
    with pytest.raises(FatalError, match="nandwrite"):
        mw.nand_write(node=TEE1_NODE, remote="/tmp/tee1.img")


def test_nand_write_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    shell = _make_shell()
    monkeypatch.setattr(mw, "adb_shell", shell)
    mw.nand_write(node=TEE1_NODE, remote="/tmp/tee1.img")


def test_prepare_write(tmp_path: pathlib.Path) -> None:
    tee1 = bytes(TEE1_SIZE)
    path, md5 = mw.prepare_write(tee1=tee1, work=tmp_path)
    assert path.exists()
    assert path.read_bytes() == tee1
    assert md5 == _md5(tee1)


def test_prepare_write_wrong_size(tmp_path: pathlib.Path) -> None:
    with pytest.raises(FatalError, match="wrong size"):
        mw.prepare_write(tee1=b"short", work=tmp_path)


def test_push_image_all_retries_fail(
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
        mw.push_image(local=image, remote="/tmp/tee1.img")


def test_push_image_ok(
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
    mw.push_image(local=image, remote="/tmp/tee1.img")


def test_read_back_md5_no_hash(monkeypatch: pytest.MonkeyPatch) -> None:
    shell = _make_shell(md5="short")
    monkeypatch.setattr(mw, "adb_shell", shell)
    with pytest.raises(FatalError, match="could not be read back"):
        mw.read_back_md5(node=TEE1_NODE, size=TEE1_SIZE)


def test_read_back_md5_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    want = "d41d8cd98f00b204e9800998ecf8427e"
    shell = _make_shell(md5=want)
    monkeypatch.setattr(mw, "adb_shell", shell)
    got = mw.read_back_md5(node=TEE1_NODE, size=TEE1_SIZE)
    assert got == want


def test_verify_tee1_match() -> None:
    mw.verify_tee1(got="abc123", want="abc123")


def test_verify_tee1_mismatch() -> None:
    with pytest.raises(FatalError, match="read-back mismatch"):
        mw.verify_tee1(got="abc123", want="def456")


def test_write_tee1_end_to_end(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
) -> None:
    tee1 = bytes(TEE1_SIZE)
    want = _md5(tee1)
    _patch_infra(monkeypatch, md5=want)
    progress = mock.MagicMock()
    monkeypatch.setattr(mw, "PROGRESS", progress)
    image = tmp_path / "tee1.img"
    image.write_bytes(tee1)
    mw.write_tee1(image=image, image_md5=want)
    progress.begin.assert_called_once()
    progress.end.assert_called_once()
