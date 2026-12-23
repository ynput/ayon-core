"""Tests for the Scene Inventory switch dialog."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any, Iterable, Optional

import pytest
from qtpy import QtWidgets

from ayon_core.tools.sceneinventory.switch_dialog import (
    dialog as dialog_module,
    folders_input,
)

PROJECT_NAME = "test"


def _new_id() -> str:
    return uuid.uuid4().hex


def _filter(
    entities: Iterable[dict[str, Any]],
    active: Optional[bool],
    **filters: Optional[Iterable[str]],
):
    values_by_key = {
        key: set(values)
        for key, values in filters.items()
        if values is not None
    }
    for entity in entities:
        if active is not None and entity["active"] != active:
            continue
        if all(
            entity[key] in values
            for key, values in values_by_key.items()
        ):
            yield dict(entity)


class FakeServer:
    """Entities of one project, queried like 'ayon_api' queries them."""

    def __init__(self):
        self.folders = {}
        self.products = {}
        self.versions = {}
        self.representations = {}

    def add_folder(self, path: str) -> str:
        folder_id = _new_id()
        self.folders[folder_id] = {
            "id": folder_id, "path": path, "active": True
        }
        return folder_id

    def add_product(self, folder_id: str, name: str) -> str:
        product_id = _new_id()
        self.products[product_id] = {
            "id": product_id,
            "name": name,
            "folderId": folder_id,
            "active": True,
        }
        return product_id

    def add_version(self, product_id: str, version: int) -> str:
        version_id = _new_id()
        self.versions[version_id] = {
            "id": version_id,
            "version": version,
            "productId": product_id,
            "active": True,
        }
        return version_id

    def add_representation(
        self, version_id: str, name: str, active: bool = True
    ) -> str:
        repre_id = _new_id()
        self.representations[repre_id] = {
            "id": repre_id,
            "name": name,
            "versionId": version_id,
            "active": active,
        }
        return repre_id

    def get_projects(self, **kwargs):
        return [{"name": PROJECT_NAME, "code": PROJECT_NAME}]

    def get_folders(
        self, project_name, folder_ids=None, active=True, fields=None
    ):
        return _filter(self.folders.values(), active, id=folder_ids)

    def get_products(
        self,
        project_name,
        product_ids=None,
        product_names=None,
        folder_ids=None,
        active=True,
        fields=None,
    ):
        return _filter(
            self.products.values(),
            active,
            id=product_ids,
            name=product_names,
            folderId=folder_ids,
        )

    def get_product_by_name(
        self, project_name, product_name, folder_id, fields=None
    ):
        return next(
            self.get_products(
                project_name,
                product_names=[product_name],
                folder_ids=[folder_id],
            ),
            None
        )

    def get_versions(
        self,
        project_name,
        version_ids=None,
        product_ids=None,
        active=True,
        fields=None,
    ):
        return _filter(
            self.versions.values(),
            active,
            id=version_ids,
            productId=product_ids,
        )

    def get_last_versions(
        self, project_name, product_ids, active=True, fields=None
    ):
        product_ids = set(product_ids)
        output = dict.fromkeys(product_ids)
        for version_entity in self.get_versions(
            project_name, product_ids=product_ids, active=active
        ):
            if version_entity["version"] < 0:
                continue
            product_id = version_entity["productId"]
            last_version = output[product_id]
            if (
                last_version is None
                or last_version["version"] < version_entity["version"]
            ):
                output[product_id] = version_entity
        return output

    def get_representations(
        self,
        project_name,
        representation_ids=None,
        representation_names=None,
        version_ids=None,
        names_by_version_ids=None,
        active=True,
        fields=None,
    ):
        repre_entities = _filter(
            self.representations.values(),
            active,
            id=representation_ids,
            name=representation_names,
            versionId=version_ids,
        )
        if names_by_version_ids is None:
            return repre_entities
        return (
            repre_entity
            for repre_entity in repre_entities
            if repre_entity["name"] in names_by_version_ids.get(
                repre_entity["versionId"], ()
            )
        )


class FakeController:
    def __init__(self, server: FakeServer, switched_repre_ids: list[str]):
        self._server = server
        self._switched_repre_ids = switched_repre_ids

    def get_current_project_name(self):
        return PROJECT_NAME

    def get_current_folder_id(self):
        return None

    def emit_event(self, *args, **kwargs):
        pass

    def register_event_callback(self, *args, **kwargs):
        pass

    def get_folder_items(self, *args, **kwargs):
        return {}

    def get_folder_type_items(self, *args, **kwargs):
        return []

    def get_folder_label(self, project_name, folder_id):
        return self._server.folders[folder_id]["path"]

    def change_representations(
        self, project_name, item_ids, representation_ids
    ):
        self._switched_repre_ids.extend(representation_ids)
        return []


@pytest.fixture
def server(monkeypatch) -> FakeServer:
    server = FakeServer()
    for name in (
        "get_projects",
        "get_folders",
        "get_products",
        "get_product_by_name",
        "get_versions",
        "get_last_versions",
        "get_representations",
    ):
        monkeypatch.setattr(
            dialog_module.ayon_api, name, getattr(server, name)
        )
    # Folders are picked in tests, the folders dialog is never shown
    monkeypatch.setattr(
        folders_input.FoldersField, "refresh", lambda self: None
    )
    return server


@pytest.fixture
def switched_repre_ids() -> list[str]:
    return []


@pytest.fixture
def error_messages(monkeypatch) -> list[str]:
    messages = []

    def _exec(message_box):
        messages.append(message_box.text())

    monkeypatch.setattr(QtWidgets.QMessageBox, "exec_", _exec, raising=False)
    return messages


@pytest.fixture
def make_dialog(qtbot, server, switched_repre_ids):
    def _make_dialog(repre_ids: list[str]):
        containers = {
            f"container{idx}": SimpleNamespace(representation_id=repre_id)
            for idx, repre_id in enumerate(repre_ids)
        }
        dialog = dialog_module.SwitchAssetDialog(
            FakeController(server, switched_repre_ids),
            PROJECT_NAME,
            containers,
        )
        qtbot.addWidget(dialog)
        dialog.refresh(init_refresh=True)
        return dialog

    return _make_dialog


def _select_folder(dialog, server: FakeServer, folder_id: str):
    dialog._folders_field.set_selected_item(
        folder_id, server.folders[folder_id]["path"]
    )
    dialog._folders_field.value_changed.emit()


def _select_value(combobox: QtWidgets.QComboBox, value: str):
    index = combobox.findText(value)
    assert index > -1, f"'{value}' is not offered"
    combobox.setCurrentIndex(index)


def _combobox_values(combobox: QtWidgets.QComboBox) -> list[str]:
    return [
        combobox.itemText(idx)
        for idx in range(combobox.count())
        if combobox.itemText(idx)
    ]


def test_folder_with_versionless_product(server, make_dialog):
    """Product without versions in the target folder is not offered."""
    maya_id = server.add_folder("/apps/maya")
    version_id = server.add_version(
        server.add_product(maya_id, "modelMain"), 1
    )
    repre_id = server.add_representation(version_id, "abc")
    photoshop_id = server.add_folder("/apps/photoshop")
    server.add_product(photoshop_id, "modelMain")

    dialog = make_dialog([repre_id])
    assert dialog._products_combox.get_valid_value() == "modelMain"
    assert dialog._representations_box.get_valid_value() == "abc"

    _select_folder(dialog, server, photoshop_id)

    assert _combobox_values(dialog._representations_box) == []
    assert dialog._repre_label.text() == "*Please select"
    assert not dialog._accept_btn.isEnabled()

    _select_folder(dialog, server, maya_id)
    _select_value(dialog._representations_box, "abc")

    assert dialog._repre_label.text() == "abc"
    assert dialog._accept_btn.isEnabled()


def test_folder_with_other_versionless_product(
    server, make_dialog, switched_repre_ids
):
    """Products without versions do not block a switch to the folder."""
    maya_id = server.add_folder("/apps/maya")
    version_id = server.add_version(
        server.add_product(maya_id, "modelMain"), 1
    )
    repre_id = server.add_representation(version_id, "abc")
    nuke_id = server.add_folder("/apps/nuke")
    target_version_id = server.add_version(
        server.add_product(nuke_id, "modelMain"), 3
    )
    target_repre_id = server.add_representation(target_version_id, "abc")
    server.add_product(nuke_id, "renderMain")

    dialog = make_dialog([repre_id])
    _select_value(dialog._products_combox, "")
    _select_value(dialog._representations_box, "")
    _select_folder(dialog, server, nuke_id)

    assert dialog._product_label.text() == "*No changes"
    assert dialog._repre_label.text() == "*No changes"
    assert dialog._accept_btn.isEnabled()

    dialog._on_accept()

    assert switched_repre_ids == [target_repre_id]


def test_refresh_error_does_not_freeze_dialog(
    server, make_dialog, monkeypatch
):
    """Dialog reacts to changes after a refresh failed."""
    maya_id = server.add_folder("/apps/maya")
    version_id = server.add_version(
        server.add_product(maya_id, "modelMain"), 1
    )
    repre_id = server.add_representation(version_id, "abc")
    dialog = make_dialog([repre_id])

    def _raise():
        raise RuntimeError("Server error")

    with monkeypatch.context() as patch:
        patch.setattr(dialog, "_get_product_box_values", _raise)
        with pytest.raises(RuntimeError):
            dialog.refresh()

    _select_folder(dialog, server, maya_id)

    assert dialog._folder_label.text() == "/apps/maya"


def test_switch_with_missing_representation(
    server, make_dialog, switched_repre_ids, error_messages
):
    """Container of a deleted representation switches to the selection."""
    maya_id = server.add_folder("/apps/maya")
    product_id = server.add_product(maya_id, "modelMain")
    repre_id = server.add_representation(
        server.add_version(product_id, 1), "abc"
    )
    latest_repre_id = server.add_representation(
        server.add_version(product_id, 2), "abc"
    )
    deleted_repre_id = _new_id()

    dialog = make_dialog([repre_id, deleted_repre_id])

    assert dialog._folder_label.text() == "*Please select"
    assert not dialog._accept_btn.isEnabled()

    _select_folder(dialog, server, maya_id)

    assert dialog._product_label.text() == "*Please select"
    assert not dialog._accept_btn.isEnabled()

    _select_value(dialog._products_combox, "modelMain")

    assert dialog._repre_label.text() == "*Please select"
    assert not dialog._accept_btn.isEnabled()

    _select_value(dialog._representations_box, "abc")

    assert dialog._accept_btn.isEnabled()

    dialog._on_accept()

    assert error_messages == []
    assert switched_repre_ids == [repre_id, latest_repre_id]


def test_switch_from_inactive_representation(
    server, make_dialog, switched_repre_ids
):
    """Container of an inactive hero representation can be switched."""
    maya_id = server.add_folder("/apps/maya")
    product_id = server.add_product(maya_id, "modelMain")
    version_id = server.add_version(product_id, 1)
    server.add_representation(version_id, "ma")
    hero_version_id = server.add_version(product_id, -1)
    inactive_repre_id = server.add_representation(
        hero_version_id, "abc", active=False
    )
    hero_repre_id = server.add_representation(hero_version_id, "ma")

    dialog = make_dialog([inactive_repre_id])

    assert dialog._folder_label.text() == "*No changes"
    assert dialog._repre_label.text() == "*Please select"
    assert not dialog._accept_btn.isEnabled()

    _select_value(dialog._representations_box, "ma")

    assert dialog._accept_btn.isEnabled()

    dialog._on_accept()

    assert switched_repre_ids == [hero_repre_id]


def test_switch_representation_missing_in_kept_version(
    server, make_dialog, switched_repre_ids, error_messages
):
    """Latest version is used when the kept one lacks the representation."""
    maya_id = server.add_folder("/apps/maya")
    product_id = server.add_product(maya_id, "modelMain")
    repre_id = server.add_representation(
        server.add_version(product_id, 1), "abc"
    )
    latest_version_id = server.add_version(product_id, 2)
    server.add_representation(latest_version_id, "abc")
    latest_repre_id = server.add_representation(latest_version_id, "ma")

    dialog = make_dialog([repre_id])
    _select_value(dialog._products_combox, "")
    _select_value(dialog._representations_box, "ma")

    assert dialog._accept_btn.isEnabled()

    dialog._on_accept()

    assert error_messages == []
    assert switched_repre_ids == [latest_repre_id]


def test_switch_error_does_not_abort_other_containers(
    server, make_dialog, switched_repre_ids, error_messages
):
    """Container without a switch target reports an error, others switch."""
    maya_id = server.add_folder("/apps/maya")
    maya_repre_id = server.add_representation(
        server.add_version(server.add_product(maya_id, "modelMain"), 1),
        "abc",
    )
    maya_render_repre_id = server.add_representation(
        server.add_version(server.add_product(maya_id, "renderMain"), 1),
        "exr",
    )
    nuke_id = server.add_folder("/apps/nuke")
    nuke_repre_id = server.add_representation(
        server.add_version(server.add_product(nuke_id, "modelMain"), 1),
        "abc",
    )
    server.add_product(nuke_id, "renderMain")

    dialog = make_dialog([nuke_repre_id, maya_repre_id])
    switched = []
    dialog.switched.connect(lambda: switched.append(True))
    _select_value(dialog._products_combox, "renderMain")
    _select_value(dialog._representations_box, "exr")

    assert dialog._accept_btn.isEnabled()

    dialog._on_accept()

    assert switched_repre_ids == [maya_render_repre_id]
    assert len(error_messages) == 1
    assert switched == [True]
