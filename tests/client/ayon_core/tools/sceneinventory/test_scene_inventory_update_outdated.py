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


def _get_menu_actions(view):
    # Same as a click on the first row followed by 'Ctrl+A'
    view.setCurrentIndex(view.model().index(0, 0))
    view.selectAll()
    indexes, active_index = view._get_selected_indexes()
    all_indexes = view._extend_to_children(indexes)
    menu = view._build_item_menu(all_indexes, active_index)
    return {
        action.text(): action
        for action in menu.actions()
        if action.text()
    }


def _trigger_menu_action(view, label):
    action = _get_menu_actions(view).get(label)
    if action is None:
        raise AssertionError(f"Action '{label}' not found in menu")
    action.trigger()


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


def _product(name, loaded_version, hero=True, version_locked=False):
    """Product with versions 1 and 2 and optionally hero version of 2.

    Args:
        name (str): Product name, used also for container object name.
        loaded_version (int): Loaded version, '-2' for the hero version.
        hero (bool): Product has a hero version.
        version_locked (bool): Container is version locked.

    """
    product_id = _uid()
    versions = [(1, False), (2, True)]
    if hero:
        versions.append((-2, True))
    version_items = {}
    for version, is_latest in versions:
        version_item = VersionItem(
            _uid(), product_id, version, "", is_latest, False
        )
        version_items[version_item.version_id] = version_item
    loaded_version_item = next(
        version_item
        for version_item in version_items.values()
        if version_item.version == loaded_version
    )
    repre_id = _uid()
    repre_info = RepresentationInfo(
        folder_id=_uid(),
        folder_path=f"/assets/{name}",
        product_id=product_id,
        product_name=name,
        product_type="model",
        product_type_icon=None,
        product_group=None,
        version_id=loaded_version_item.version_id,
        representation_name="abc",
    )
    container = {
        "representation": repre_id,
        "loader": "FakeLoader",
        "namespace": f"{name}_01",
        "objectName": f"{name}_CON",
        "version_locked": version_locked,
    }
    return container, repre_id, repre_info, product_id, version_items


def _missing_container():
    """Container of a removed representation ("NOT FOUND")."""
    return {
        "representation": _uid(),
        "loader": "FakeLoader",
        "namespace": "missing_01",
        "objectName": "missing_CON",
    }


def _get_enabled_by_label(view, labels):
    actions = _get_menu_actions(view)
    return {
        label: actions[label].isEnabled()
        for label in labels
        if label in actions
    }


VERSION_ACTION_LABELS = (
    "Switch to versioned",
    "Update to latest",
    "Change to hero",
    "Set version",
    "Version up",
    "Version down",
)


def test_menu_disables_actions_without_items_to_process(qtbot):
    """Actions which have nothing to process are disabled.

    Item on the latest version (and a "NOT FOUND" item) can't be updated
    to latest or one version up.
    """
    _controller, view = _create_view(
        qtbot,
        [_product("chair", 2, hero=False)],
        extra_containers=[_missing_container()],
    )

    assert _get_enabled_by_label(view, VERSION_ACTION_LABELS) == {
        "Update to latest": False,
        "Set version": True,
        "Version up": False,
        "Version down": True,
    }


def test_menu_hero_actions_without_items_to_process(qtbot):
    """'Change to hero' is disabled if all items are on hero version."""
    _controller, view = _create_view(qtbot, [_product("chair", -2)])

    assert _get_enabled_by_label(view, VERSION_ACTION_LABELS) == {
        "Switch to versioned": True,
        "Update to latest": True,
        "Change to hero": False,
        "Set version": True,
        "Version up": False,
        "Version down": True,
    }


def test_menu_disables_version_actions_of_locked_items(qtbot):
    """Version locked items are never updated."""
    _controller, view = _create_view(
        qtbot, [_product("chair", 1, version_locked=True)]
    )

    actions = _get_menu_actions(view)

    assert _get_enabled_by_label(view, VERSION_ACTION_LABELS) == {
        "Update to latest": False,
        "Change to hero": False,
        "Set version": False,
        "Version up": False,
        "Version down": False,
    }
    assert actions["Switch Folder"].isEnabled()
    assert actions["Remove items"].isEnabled()


def test_menu_of_not_found_items_has_only_remove(qtbot):
    """Only "NOT FOUND" items selected can only be removed."""
    _controller, view = _create_view(
        qtbot, [], extra_containers=[_missing_container()]
    )

    actions = _get_menu_actions(view)

    assert _get_enabled_by_label(view, VERSION_ACTION_LABELS) == {}
    assert "Switch Folder" not in actions
    assert actions["Remove items"].isEnabled()


def test_disabled_actions_explain_why_in_tooltip(qtbot):
    """Tooltip of a disabled action lists why the items are skipped."""
    _controller, view = _create_view(
        qtbot,
        [
            _product("chair", 2),
            _product("lamp", 2),
            _product("table", 1, version_locked=True),
        ],
        extra_containers=[_missing_container()],
    )

    tooltips = {
        label: action.toolTip()
        for label, action in _get_menu_actions(view).items()
        if not action.isEnabled()
    }

    assert tooltips == {
        "Update to latest": (
            "Nothing to update:\n"
            "• Already on the latest version\n"
            "• Not found\n"
            "• Version locked"
        ),
        "Version up": (
            "Nothing to update:\n"
            "• No newer version\n"
            "• Not found\n"
            "• Version locked"
        ),
    }


def test_disabled_action_tooltip_is_shown_on_hover(qtbot):
    """Menu shows tooltip of a disabled action under the cursor."""
    from qtpy import QtCore, QtGui, QtWidgets

    _controller, view = _create_view(
        qtbot, [_product("chair", 1, version_locked=True)]
    )
    action = _get_menu_actions(view)["Set version"]
    menu = action.parent()
    with qtbot.waitExposed(menu):
        menu.popup(QtCore.QPoint(0, 0))

    pos = menu.actionGeometry(action).center()
    event = QtGui.QHelpEvent(
        QtCore.QEvent.ToolTip, pos, menu.mapToGlobal(pos)
    )
    QtWidgets.QApplication.sendEvent(menu, event)

    assert not action.isEnabled()
    assert QtWidgets.QToolTip.text() == (
        "Nothing to update:\n• Version locked"
    )
    menu.close()


def test_set_version_gets_only_updatable_items(qtbot, monkeypatch):
    """'Set version' skips version locked and "NOT FOUND" items."""
    dialog_calls = []
    monkeypatch.setattr(
        SceneInventoryView,
        "_show_version_dialog",
        lambda self, item_ids, active_repre_id: dialog_calls.append(
            item_ids
        ),
    )
    controller, view = _create_view(
        qtbot,
        [
            _product("chair", 1),
            _product("table", 1, version_locked=True),
        ],
        extra_containers=[_missing_container()],
    )

    _trigger_menu_action(view, "Set version")

    assert len(dialog_calls) == 1
    containers_by_id = controller.get_containers_by_item_ids(
        dialog_calls[0]
    )
    assert [
        container["objectName"] for container in containers_by_id.values()
    ] == ["chair_CON"]


def test_update_to_latest_skips_up_to_date_containers(qtbot, update_calls):
    """'Update to latest' should not reload items already on latest."""
    _controller, view = _create_view(
        qtbot, [_product("chair", 1), _product("table", 2)]
    )

    _trigger_menu_action(view, "Update to latest")

    assert update_calls == [("chair_CON", -1)]


def test_change_to_hero_skips_hero_containers(qtbot, update_calls):
    """'Change to hero' should not reload items already on hero."""
    _controller, view = _create_view(
        qtbot, [_product("chair", 1), _product("table", -2)]
    )

    _trigger_menu_action(view, "Change to hero")

    assert [name for name, _version in update_calls] == ["chair_CON"]


def test_switch_to_versioned_skips_not_found_containers(
    qtbot, update_calls
):
    """'Switch to versioned' updates each hero item once.

    "NOT FOUND" items and items which are not on hero version are skipped.
    """
    _controller, view = _create_view(
        qtbot,
        [
            _product("chair", -2),
            _product("table", -2),
            _product("lamp", 1),
        ],
        extra_containers=[_missing_container()],
    )

    _trigger_menu_action(view, "Switch to versioned")

    assert sorted(update_calls) == [("chair_CON", 2), ("table_CON", 2)]


@pytest.mark.parametrize(
    "step, expected",
    [
        (1, [("chair_CON", 2)]),
        (-1, [("lamp_CON", 1), ("table_CON", 1)]),
        (None, [("chair_CON", -1), ("lamp_CON", -1)]),
    ],
)
def test_version_shortcuts_step_from_current_version(
    qtbot, update_calls, step, expected
):
    """Version shortcuts step each item from its own current version.

    Hero version is stepped from the version it represents. Items without
    a version to step to are not updated.
    """
    _controller, view = _create_view(
        qtbot,
        [
            _product("chair", 1),
            _product("table", 2),
            _product("lamp", -2),
        ],
    )
    view.selectAll()

    if step is None:
        view._on_version_latest_shortcut()
    else:
        view._on_version_step_shortcut(step)

    assert sorted(update_calls) == expected
