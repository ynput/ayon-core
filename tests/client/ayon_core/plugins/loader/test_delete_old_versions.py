"""Delete Versions keeps going when files can't be removed."""
from __future__ import annotations

import json
import os
import shutil
from types import SimpleNamespace

import pytest

from ayon_core.plugins.loader import delete_old_versions
from ayon_core.plugins.loader.delete_old_versions import DeleteOldVersions

VERSIONS = ("v001", "v002", "v003")


class FakeOperationsSession:
    deleted = []

    def delete_entity(self, project_name, entity_type, entity_id):
        self.deleted.append((entity_type, entity_id))

    def commit(self):
        pass


class FakeEntities:
    def get_versions(self, version_ids):
        return [
            {"id": version_id, "productId": "product", "version": int(v[1:])}
            for v in VERSIONS
            for version_id in [f"version_{v}"]
            if version_id in version_ids
        ]

    def get_products(self, product_ids):
        return [{"id": "product", "name": "renderMain"}]


@pytest.fixture
def publish_dir(tmp_path_factory, monkeypatch):
    """Three published versions with two representations each."""
    root = tmp_path_factory.mktemp("publish")
    filepaths_by_repre_id = {}
    repre_ids_by_version_id = {}
    for version in VERSIONS:
        version_dir = root / version
        version_dir.mkdir()
        repre_ids = []
        for ext in ("exr", "mov"):
            filepath = version_dir / f"render_{version}.{ext}"
            filepath.write_text("data")
            repre_id = f"repre_{version}_{ext}"
            filepaths_by_repre_id[repre_id] = [str(filepath)]
            repre_ids.append(repre_id)
        repre_ids_by_version_id[f"version_{version}"] = repre_ids

    monkeypatch.setattr(
        DeleteOldVersions,
        "_get_representations_data",
        lambda self, selection, version_ids: (
            0, repre_ids_by_version_id, filepaths_by_repre_id
        ),
    )
    monkeypatch.setattr(
        DeleteOldVersions,
        "_get_candidate_products_to_delete",
        lambda self, selection, version_ids: set(),
    )
    FakeOperationsSession.deleted = []
    monkeypatch.setattr(
        delete_old_versions, "OperationsSession", FakeOperationsSession
    )
    return root


def _make_undeletable(monkeypatch, locked_path):
    """Fail removing anything at or below 'locked_path'."""
    locked_path = str(locked_path)
    real_remove = os.remove
    real_rmtree = shutil.rmtree

    def remove(path, *args, **kwargs):
        if str(path) == locked_path:
            raise PermissionError(13, "Access is denied", str(path))
        return real_remove(path, *args, **kwargs)

    def rmtree(path, ignore_errors=False, *args, **kwargs):
        if str(path) == os.path.dirname(locked_path):
            # Remove what can be removed, like a locked file would
            for name in os.listdir(path):
                child = os.path.join(path, name)
                if child != locked_path:
                    real_remove(child)
            if ignore_errors:
                return
            raise PermissionError(13, "Access is denied", locked_path)
        return real_rmtree(path, ignore_errors, *args, **kwargs)

    monkeypatch.setattr(delete_old_versions.os, "remove", remove)
    monkeypatch.setattr(delete_old_versions.shutil, "rmtree", rmtree)


def _run(remove_publish_folder: bool):
    form_values = {
        "version_ids": json.dumps([f"version_{v}" for v in VERSIONS]),
        "remove_publish_folder": remove_publish_folder,
        "delete_value": "delete",
    }
    action = DeleteOldVersions(context=None)
    selection = SimpleNamespace(entities=FakeEntities())
    return action._delete_versions_step("project", form_values, selection)


@pytest.mark.parametrize("remove_publish_folder", [False, True])
def test_continues_past_undeletable_file(
    publish_dir, monkeypatch, remove_publish_folder
):
    locked = publish_dir / "v002" / "render_v002.exr"
    _make_undeletable(monkeypatch, locked)

    result = _run(remove_publish_folder)

    assert not result.success
    assert "renderMain v002" in result.message
    assert "v001" not in result.message
    assert "v003" not in result.message

    # Everything except the locked file is removed from disk
    assert locked.exists()
    assert not (publish_dir / "v002" / "render_v002.mov").exists()
    for version in ("v001", "v003"):
        assert not (publish_dir / version / f"render_{version}.exr").exists()
        assert not (publish_dir / version / f"render_{version}.mov").exists()

    # The version with the locked file and its representation stay on
    # the server, so the action can be run again for it
    deleted = set(FakeOperationsSession.deleted)
    assert ("version", "version_v001") in deleted
    assert ("version", "version_v003") in deleted
    assert ("version", "version_v002") not in deleted
    assert ("representation", "repre_v002_exr") not in deleted


@pytest.mark.parametrize("remove_publish_folder", [False, True])
def test_deletes_all_when_files_removed(publish_dir, remove_publish_folder):
    result = _run(remove_publish_folder)

    assert result.success
    assert len(FakeOperationsSession.deleted) == 9
    for version in VERSIONS:
        version_dir = publish_dir / version
        assert not (version_dir / f"render_{version}.exr").exists()
        assert version_dir.exists() is not remove_publish_folder
