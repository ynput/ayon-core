"""Tests of the scene inventory view context menu actions."""
from __future__ import annotations

import uuid

import pytest

from ayon_core.tools.sceneinventory import view as view_module
from ayon_core.tools.sceneinventory.view import SceneInventoryView
from ayon_core.tools.sceneinventory.models.containers import (
    ContainerItem,
    RepresentationInfo,
    VersionItem,
)

PROJECT_NAME = "test_project"


def _uid():
    return uuid.uuid4().hex


class _FakeController:
    """Scene inventory controller with in-memory containers.

    'reset' creates new item ids like 'ContainersModel' does when it
    collects containers from the host again.
    """

    def __init__(self, containers, repre_infos, version_items_by_product):
        self._containers = containers
        self._repre_infos = repre_infos
        self._version_items_by_product = version_items_by_product
        self._containers_by_id = {}
        self._items_by_id = {}
        self.reset()

    def reset(self, force=False):
        self._containers_by_id = {}
        self._items_by_id = {}
        for container in self._containers:
            item = ContainerItem.from_container_data(PROJECT_NAME, container)
            self._containers_by_id[item.item_id] = container
            self._items_by_id[item.item_id] = item

    def is_sitesync_enabled(self):
        return False

    def get_container_items(self):
        return list(self._items_by_id.values())

    def get_container_items_by_id(self, item_ids):
        return {
            item_id: self._items_by_id.get(item_id)
            for item_id in item_ids
        }

    def get_containers_by_item_ids(self, item_ids):
        return {
            item_id: self._containers_by_id.get(item_id)
            for item_id in item_ids
        }

    def get_representation_info_items(self, project_name, repre_ids):
        return {
            repre_id: self._repre_infos.get(
                repre_id, RepresentationInfo.new_invalid()
            )
            for repre_id in repre_ids
        }

    def get_version_items(self, project_name, product_ids):
        return {
            product_id: dict(self._version_items_by_product[product_id])
            for product_id in product_ids
        }

    def get_representations_site_progress(self, project_name, repre_ids):
        return {
            repre_id: {"active_site": 0, "remote_site": 0}
            for repre_id in repre_ids
        }

    def get_sites_information(self, project_name):
        return {"active_site_provider": None, "remote_site_provider": None}

    def get_site_provider_icons(self):
        return {}

    def get_project_status_items(self, project_name=None):
        return []


def _hero_product(name):
    """Product with versions 1, 2 and hero version of 2 loaded."""
    product_id = _uid()
    folder_id = _uid()
    v1 = VersionItem(_uid(), product_id, 1, "", False, False)
    v2 = VersionItem(_uid(), product_id, 2, "", True, False)
    hero = VersionItem(_uid(), product_id, -2, "", True, False)
    repre_id = _uid()
    repre_info = RepresentationInfo(
        folder_id=folder_id,
        folder_path=f"/assets/{name}",
        product_id=product_id,
        product_name=name,
        product_type="model",
        product_type_icon=None,
        product_group=None,
        version_id=hero.version_id,
        representation_name="abc",
    )
    container = {
        "representation": repre_id,
        "loader": "FakeLoader",
        "namespace": f"{name}_01",
        "objectName": f"{name}_CON",
    }
    version_items = {v.version_id: v for v in (v1, v2, hero)}
    return container, repre_id, repre_info, product_id, version_items


def _create_view(qtbot, products, extra_containers=()):
    containers = [p[0] for p in products] + list(extra_containers)
    repre_infos = {p[1]: p[2] for p in products}
    version_items = {p[3]: p[4] for p in products}
    controller = _FakeController(containers, repre_infos, version_items)
    view = SceneInventoryView(controller, None)
    qtbot.addWidget(view)
    view.refresh()
    view.expandAll()
    return controller, view


def _trigger_menu_action(view, label):
    # Same as a click on the first row followed by 'Ctrl+A'
    view.setCurrentIndex(view.model().index(0, 0))
    view.selectAll()
    indexes, active_index = view._get_selected_indexes()
    all_indexes = view._extend_to_children(indexes)
    menu = view._build_item_menu(all_indexes, active_index)
    for action in menu.actions():
        if action.text() == label:
            action.trigger()
            return
    raise AssertionError(f"Action '{label}' not found in menu")


@pytest.fixture
def update_calls(monkeypatch):
    calls = []

    def _update_container(container, version):
        calls.append((container["objectName"], version))

    monkeypatch.setattr(view_module, "update_container", _update_container)
    return calls


def _outdated_product(name):
    """Product with versions 1 and 2, version 1 loaded."""
    container, repre_id, repre_info, product_id, version_items = (
        _hero_product(name)
    )
    v1 = next(v for v in version_items.values() if v.version == 1)
    repre_info.version_id = v1.version_id
    return container, repre_id, repre_info, product_id, version_items


def test_update_all_skips_not_found_containers(
    qtbot, update_calls, monkeypatch
):
    """'Update all' should update only outdated containers.

    Containers of removed representations ("NOT FOUND") can't be updated,
    'update_container' fails on them and the view shows a modal error
    dialog per container.
    """
    error_dialogs = []
    monkeypatch.setattr(
        SceneInventoryView,
        "_show_version_error_dialog",
        lambda self, version, item_ids, exc: error_dialogs.append(item_ids),
    )
    products = [_outdated_product("chair")]
    missing_container = {
        "representation": _uid(),
        "loader": "FakeLoader",
        "namespace": "missing_01",
        "objectName": "missing_CON",
    }
    _controller, view = _create_view(
        qtbot, products, extra_containers=[missing_container]
    )

    view.update_all()

    assert update_calls == [("chair_CON", -1)]


def test_update_to_latest_skips_not_found_containers(
    qtbot, update_calls, monkeypatch
):
    """Context menu 'Update to latest' should skip "NOT FOUND" items."""
    monkeypatch.setattr(
        SceneInventoryView,
        "_show_version_error_dialog",
        lambda self, version, item_ids, exc: None,
    )
    products = [_outdated_product("chair")]
    missing_container = {
        "representation": _uid(),
        "loader": "FakeLoader",
        "namespace": "missing_01",
        "objectName": "missing_CON",
    }
    _controller, view = _create_view(
        qtbot, products, extra_containers=[missing_container]
    )

    _trigger_menu_action(view, "Update to latest")

    assert update_calls == [("chair_CON", -1)]
