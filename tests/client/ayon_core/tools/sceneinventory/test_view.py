"""Scene inventory view: auto hidden columns and state kept on refresh."""
from __future__ import annotations

from qtpy import QtCore

from ayon_core.tools.sceneinventory.model import InventoryModel
from ayon_core.tools.sceneinventory.view import SceneInventoryView
from ayon_core.tools.utils.lib import iter_model_rows
from ayon_core.ui.components.table_model import TableColumn
from ayon_core.ui.components.views import ColumnState


def _view(qtbot):
    model = InventoryModel([
        TableColumn("label", "Label"),
        TableColumn("count", "Count"),
    ])
    model.set_tree_mode(True, False)
    proxy = QtCore.QSortFilterProxyModel()
    proxy.setSourceModel(model)
    view = SceneInventoryView(controller=None)
    qtbot.addWidget(view)
    view.set_inventory_model(model, proxy)
    return view


def _visible(view):
    return {state.name: state.visible for state in view.get_column_state()}


def _set_groups(view, item_ids_by_group_id):
    rows_by_parent_id = {
        None: [
            {"id": group_id, "label": group_id, "has_children": True}
            for group_id in item_ids_by_group_id
        ]
    }
    for group_id, item_ids in item_ids_by_group_id.items():
        rows_by_parent_id[group_id] = [
            {
                "id": item_id,
                "label": item_id,
                "_is_container": True,
                "_item_id": item_id,
            }
            for item_id in item_ids
        ]
    view.model().sourceModel().set_rows(rows_by_parent_id)


def _index(view, row_id):
    return next(
        index
        for index in iter_model_rows(view.model())
        if index.data(QtCore.Qt.UserRole)["id"] == row_id
    )


def _selected_ids(view):
    return {
        index.data(QtCore.Qt.UserRole)["id"]
        for index in view.selectionModel().selectedRows()
    }


def _current_id(view):
    return view.currentIndex().data(QtCore.Qt.UserRole)["id"]


def test_auto_hidden_column_keeps_its_visibility(qtbot):
    view = _view(qtbot)
    header = view.header()

    view.set_auto_hidden_columns({"count"})
    assert header.isSectionHidden(1)
    assert _visible(view) == {"label": True, "count": True}

    view.set_auto_hidden_columns(set())
    assert not header.isSectionHidden(1)


def test_column_state_set_while_auto_hidden_applies_later(qtbot):
    view = _view(qtbot)
    header = view.header()
    view.set_auto_hidden_columns({"count"})

    view.set_column_state([
        ColumnState("label", True), ColumnState("count", False)
    ])
    assert _visible(view) == {"label": True, "count": False}
    view.set_auto_hidden_columns(set())
    assert header.isSectionHidden(1)

    view.set_auto_hidden_columns({"count"})
    view.set_column_state([
        ColumnState("label", True), ColumnState("count", True)
    ])
    assert header.isSectionHidden(1)
    view.set_auto_hidden_columns(set())
    assert not header.isSectionHidden(1)


def test_refresh_keeps_group_selected_when_its_id_changes(qtbot):
    view = _view(qtbot)
    _set_groups(view, {"grp:v1": ["a", "b"], "grp:other": ["c"]})
    view.setCurrentIndex(_index(view, "grp:v1"))

    # Version update: the containers are in a group of the new version
    _set_groups(view, {"grp:v2": ["a", "b"], "grp:other": ["c"]})
    assert _selected_ids(view) == {"grp:v2"}
    assert _current_id(view) == "grp:v2"


def test_refresh_selects_containers_moved_to_another_group(qtbot):
    view = _view(qtbot)
    _set_groups(view, {"grp:v1": ["a"], "grp:v2": ["c"]})
    view.setCurrentIndex(_index(view, "grp:v1"))

    _set_groups(view, {"grp:v2": ["a", "c"]})
    assert _selected_ids(view) == {"a"}
    assert _current_id(view) == "a"
    assert view.isExpanded(_index(view, "grp:v2"))


def test_refresh_keeps_selected_container_visible(qtbot):
    view = _view(qtbot)
    _set_groups(view, {"grp:v1": ["a", "b"], "grp:other": ["c"]})
    view.expand(_index(view, "grp:v1"))
    view.setCurrentIndex(_index(view, "a"))

    _set_groups(view, {"grp:v2": ["a"], "grp:v1": ["b"], "grp:other": ["c"]})
    assert _selected_ids(view) == {"a"}
    assert _current_id(view) == "a"
    assert view.isExpanded(_index(view, "grp:v2"))
    assert view.isExpanded(_index(view, "grp:v1"))
    assert not view.isExpanded(_index(view, "grp:other"))


def _set_children(view, child_ids_by_item_id):
    """Containers with child containers in one group."""
    def container(item_id, **kwargs):
        return {
            "id": item_id,
            "label": item_id,
            "_is_container": True,
            "_item_id": item_id,
            **kwargs,
        }

    view.model().sourceModel().set_rows({
        None: [{"id": "grp", "label": "grp", "has_children": True}],
        "grp": [
            container(item_id, has_children=True)
            for item_id in child_ids_by_item_id
        ],
        **{
            item_id: [container(child_id) for child_id in child_ids]
            for item_id, child_ids in child_ids_by_item_id.items()
        },
    })


def test_parent_container_is_selected_without_its_children(qtbot):
    view = _view(qtbot)
    _set_children(view, {"media": ["clip_a", "clip_b"]})

    view.setCurrentIndex(_index(view, "media"))
    assert view.get_selected_item_ids() == {"media"}
    view.setCurrentIndex(_index(view, "clip_a"))
    assert view.get_selected_item_ids() == {"clip_a"}
    view.setCurrentIndex(_index(view, "grp"))
    assert view.get_selected_item_ids() == {"media"}


def test_refresh_keeps_child_selected_under_new_parent(qtbot):
    view = _view(qtbot)
    _set_children(view, {"media_v1": ["clip_a", "clip_b"], "other": ["c"]})
    view.expand(_index(view, "grp"))
    view.expand(_index(view, "media_v1"))
    view.setCurrentIndex(_index(view, "clip_a"))

    # Version update of one clip: it moves to another media pool item
    _set_children(
        view, {"media_v1": ["clip_b"], "media_v2": ["clip_a"], "other": ["c"]}
    )
    assert _selected_ids(view) == {"clip_a"}
    assert view.isExpanded(_index(view, "media_v1"))
    assert view.isExpanded(_index(view, "media_v2"))
    assert not view.isExpanded(_index(view, "other"))


def test_refresh_keeps_child_rows_collapsed(qtbot):
    view = _view(qtbot)
    _set_children(view, {"media": ["clip_a"]})
    view.expand(_index(view, "grp"))

    _set_children(view, {"media": ["clip_a"]})
    assert view.isExpanded(_index(view, "grp"))
    assert not view.isExpanded(_index(view, "media"))
