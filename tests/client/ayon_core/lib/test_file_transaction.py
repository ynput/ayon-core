"""Tests for 'ayon_core.lib.file_transaction'."""
from __future__ import annotations

from unittest import mock

import pytest

from ayon_core.lib import file_transaction
from ayon_core.lib.file_transaction import FileTransaction


@pytest.fixture
def tmp_path(tmp_path_factory):
    """Give every test its own directory.

    The `pytest-ayon` plugin replaces the built-in `tmp_path` fixture with a
    session-scoped one, which would share files between tests.
    """
    return tmp_path_factory.mktemp("test")


def _partial_copy(src, dst):
    """Copy that fails half way, e.g. disk full or network share gone."""
    with open(dst, "w") as stream:
        stream.write("partial")
    raise OSError("No space left on device")


def _process_with_failing_copy(transaction: FileTransaction) -> None:
    with mock.patch.object(file_transaction, "copyfile", _partial_copy):
        with pytest.raises(OSError):
            transaction.process()


def test_rollback_after_failed_copy_restores_original(tmp_path):
    src = tmp_path / "src.txt"
    src.write_text("new")
    dst = tmp_path / "publish" / "file.txt"
    dst.parent.mkdir()
    dst.write_text("original")

    transaction = FileTransaction()
    transaction.add(str(src), str(dst))
    _process_with_failing_copy(transaction)
    transaction.rollback()

    assert dst.read_text() == "original"
    assert [path.name for path in dst.parent.iterdir()] == ["file.txt"]


def test_rollback_after_failed_copy_removes_partial_new_file(tmp_path):
    src = tmp_path / "src.txt"
    src.write_text("new")
    dst = tmp_path / "publish" / "file.txt"

    transaction = FileTransaction()
    transaction.add(str(src), str(dst))
    _process_with_failing_copy(transaction)
    transaction.rollback()

    assert not dst.exists()


def test_stale_backup_does_not_block_overwrite(tmp_path):
    """A '.bak' left by an earlier transaction must not fail the next one.

    'finalize' only logs when it can't remove a backup (e.g. the old file
    is still open by a viewer on Windows), so the '.bak' stays on disk.
    """
    src = tmp_path / "src.txt"
    src.write_text("new")
    dst = tmp_path / "file.txt"
    dst.write_text("original")
    (tmp_path / "file.txt.bak").write_text("stale backup")

    transaction = FileTransaction()
    transaction.add(str(src), str(dst))
    transaction.process()
    transaction.finalize()

    assert dst.read_text() == "new"
