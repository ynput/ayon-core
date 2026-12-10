"""Delete Versions must only remove files once the server delete succeeded."""
from __future__ import annotations

import json

import pytest
from ayon_api.exceptions import FailedOperations

from ayon_core.plugins.loader import delete_old_versions
from ayon_core.plugins.loader.delete_old_versions import DeleteOldVersions


class FakeOperationsSession:
    fail = False
    deleted = []

    def delete_entity(self, project_name, entity_type, entity_id):
        self.deleted.append((entity_type, entity_id))

    def commit(self):
        if self.fail:
            raise FailedOperations("Delete access denied")


@pytest.fixture
def publish_dirs(tmp_path_factory, monkeypatch):
    """Two published versions with one file each."""
    tmp_path = tmp_path_factory.mktemp("publish")
    filepaths_by_repre_id = {}
    for version in ("v001", "v002"):
        publish_dir = tmp_path / version
        publish_dir.mkdir()
        filepath = publish_dir / f"file_{version}.exr"
        filepath.write_text("data")
        filepaths_by_repre_id[f"repre_{version}"] = [str(filepath)]

    repre_ids_by_version_id = {
        f"version_{version}": [f"repre_{version}"]
        for version in ("v001", "v002")
    }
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
    return tmp_path


def _run(remove_publish_folder: bool):
    form_values = {
        "version_ids": json.dumps(["version_v001", "version_v002"]),
        "remove_publish_folder": remove_publish_folder,
        "delete_value": "delete",
    }
    action = DeleteOldVersions(context=None)
    return action._delete_versions_step("project", form_values, None)


@pytest.mark.parametrize("remove_publish_folder", [False, True])
def test_files_kept_when_server_delete_fails(
    publish_dirs, monkeypatch, remove_publish_folder
):
    monkeypatch.setattr(FakeOperationsSession, "fail", True)

    result = _run(remove_publish_folder)

    assert not result.success
    assert "Delete access denied" in result.message
    assert (publish_dirs / "v001" / "file_v001.exr").exists()
    assert (publish_dirs / "v002" / "file_v002.exr").exists()


@pytest.mark.parametrize("remove_publish_folder", [False, True])
def test_files_removed_after_server_delete(
    publish_dirs, remove_publish_folder
):
    result = _run(remove_publish_folder)

    assert result.success
    assert ("version", "version_v001") in FakeOperationsSession.deleted
    assert ("representation", "repre_v002") in FakeOperationsSession.deleted
    for version in ("v001", "v002"):
        publish_dir = publish_dirs / version
        assert not (publish_dir / f"file_{version}.exr").exists()
        assert publish_dir.exists() is not remove_publish_folder
