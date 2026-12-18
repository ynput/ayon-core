"""Tests for the loader action items of the Browser actions model."""

from __future__ import annotations

import sys
import types
from unittest.mock import Mock

import ayon_api
import pytest

if "qargparse" not in sys.modules:
    sys.modules["qargparse"] = types.ModuleType("qargparse")

from ayon_core.tools.browser.abstract import ActionItem, LoadersGrouping
from ayon_core.tools.browser.models import actions as actions_module
from ayon_core.tools.browser.models.actions import (
    LOADER_PLUGIN_ID,
    LoaderActionsModel,
)
from ayon_core.tools.browser.ui.actions_utils import _get_group_key


def _loader(name: str, label: str, order: int) -> type:
    """Minimal stand-in for a loader plugin class."""
    return type(
        name,
        (),
        {
            "label": label,
            "order": order,
            "icon": None,
            "is_multiple_contexts_compatible": False,
            "get_options": classmethod(lambda cls, contexts: []),
        },
    )


_ImageLoader = _loader("ImageLoader", "Load image", 0)
_ReferenceLoader = _loader("ReferenceLoader", "Reference", -10)
# Different loader with the label of the image loader
_OtherImageLoader = _loader("OtherImageLoader", "Load image", 20)
_ProductLoader = _loader("ProductLoader", "Delete old versions", 35)


def _repre_context(repre_id: str, repre_name: str) -> dict:
    return {"representation": {"id": repre_id, "name": repre_name}}


@pytest.fixture
def model(monkeypatch):
    model = LoaderActionsModel(Mock())
    monkeypatch.setattr(
        model,
        "_get_loaders",
        lambda project_name: (
            [_ProductLoader],
            [_ImageLoader, _ReferenceLoader],
        ),
    )
    # The reference loader is only compatible with the 'exr' representation
    monkeypatch.setattr(
        actions_module,
        "filter_repre_contexts_by_loader",
        lambda repre_contexts, loader: [
            repre_context
            for repre_context in repre_contexts
            if loader is not _ReferenceLoader
            or repre_context["representation"]["name"] == "exr"
        ],
    )
    return model


def _get_items(model, loaders_grouping: LoadersGrouping):
    version_context_by_id = {
        "version1": {
            "product": {"id": "product1"},
            "folder": {"id": "folder1"},
        }
    }
    repre_context_by_id = {
        "repre1": _repre_context("repre1", "exr"),
        "repre2": _repre_context("repre2", "png"),
    }
    return model._get_action_items_for_contexts(
        "demo", version_context_by_id, repre_context_by_id, loaders_grouping
    )


def _labels(items: list[ActionItem]) -> list[tuple[str, str]]:
    return sorted((item.group_label or "", item.label) for item in items)


def test_repre_loader_items_ungrouped(model):
    items = _get_items(model, LoadersGrouping.UNGROUPED)

    assert _labels(items) == [
        ("", "Delete old versions"),
        ("", "Load image (exr)"),
        ("", "Load image (png)"),
        ("", "Reference (exr)"),
    ]


def test_repre_loader_items_grouped_by_loader(model):
    items = _get_items(model, LoadersGrouping.GROUPED)

    # Loaders that load a whole version have no representation to list
    assert _labels(items) == [
        ("", "Delete old versions"),
        ("Load image", "exr"),
        ("Load image", "png"),
        ("Reference", "exr"),
    ]


def test_repre_loader_items_grouped_if_multiple(model):
    items = _get_items(model, LoadersGrouping.GROUPED_IF_MULTIPLE)

    # The reference loader matches a single representation
    assert _labels(items) == [
        ("", "Delete old versions"),
        ("", "Reference (exr)"),
        ("Load image", "exr"),
        ("Load image", "png"),
    ]


@pytest.mark.parametrize("loaders_grouping", list(LoadersGrouping))
def test_grouping_does_not_change_what_is_loaded(model, loaders_grouping):
    def _trigger_data(items):
        return sorted(
            (
                item.identifier,
                item.data["loader"],
                item.data["entity_type"],
                sorted(item.data["entity_ids"]),
                item.order,
            )
            for item in items
        )

    ungrouped_items = _get_items(model, LoadersGrouping.UNGROUPED)
    items = _get_items(model, loaders_grouping)

    assert _trigger_data(items) == _trigger_data(ungrouped_items)
    assert {item.identifier for item in items} == {LOADER_PLUGIN_ID}


def test_loaders_with_same_label_get_their_own_submenu(model, monkeypatch):
    monkeypatch.setattr(
        model,
        "_get_loaders",
        lambda project_name: ([], [_ImageLoader, _OtherImageLoader]),
    )

    items = _get_items(model, LoadersGrouping.GROUPED)

    assert {item.group_label for item in items} == {"Load image"}
    orders_by_group_key = {}
    for item in items:
        orders_by_group_key.setdefault(_get_group_key(item), set()).add(
            item.order
        )
    # A submenu per loader, each at the position of its own order
    assert sorted(orders_by_group_key.values(), key=min) == [{0}, {20}]


def test_loader_actions_with_same_group_label_share_a_submenu():
    items = [
        ActionItem(
            f"action.{idx}",
            label=f"Action {idx}",
            group_label="Group",
            icon=None,
            tooltip=None,
            order=idx,
            data={"loader": idx},
            options=None,
            alternative_launch_items=[],
        )
        for idx in range(2)
    ]

    assert len({_get_group_key(item) for item in items}) == 1


@pytest.fixture
def server(monkeypatch):
    """Serve three shots with a version and an 'exr' representation each.

    Like a server, entities come in its own order, here sorted by id, not
    in the order they are asked for. Yields the names of the called getters.
    """
    calls = []
    entities = []
    for idx in (1, 2, 3):
        entities.extend([
            {"id": f"folder{idx}", "name": f"sh0{idx}0"},
            {
                "id": f"product{idx}",
                "name": "plateMain",
                "folderId": f"folder{idx}",
            },
            {
                "id": f"version{idx}",
                "version": 1,
                "productId": f"product{idx}",
            },
            {
                "id": f"repre{idx}",
                "name": "exr",
                "versionId": f"version{idx}",
            },
        ])
    entities.sort(key=lambda entity: entity["id"])

    def _getter(getter_name, filter_arg):
        def _get_entities(project_name, fields=None, **kwargs):
            calls.append(getter_name)
            key, entity_ids = next(
                (key, value)
                for key, value in kwargs.items()
                if value is not None
            )
            # Filter by own ids, or by parent ids like 'version_ids'
            key = "id" if key == filter_arg else f"{key[:-4]}Id"
            return [
                entity
                for entity in entities
                if entity.get(key) in entity_ids
            ]
        return _get_entities

    monkeypatch.setattr(
        ayon_api, "get_project", lambda project_name: {"name": project_name}
    )
    for getter_name, filter_arg in (
        ("get_folders", "folder_ids"),
        ("get_products", "product_ids"),
        ("get_versions", "version_ids"),
        ("get_representations", "representation_ids"),
    ):
        monkeypatch.setattr(
            ayon_api, getter_name, _getter(getter_name, filter_arg)
        )
    monkeypatch.setattr(
        ayon_api, "get_representations_hierarchy", lambda *args, **kw: {}
    )
    return calls


def _get_menu_item(
    model, monkeypatch, loader, selected_ids, selected_entity_type
) -> ActionItem:
    """Context menu item of a loader for the selection."""
    monkeypatch.setattr(
        model._loader_actions, "get_action_items", lambda selection: []
    )
    monkeypatch.setattr(
        model, "_get_loader_by_identifier", lambda *args: loader
    )
    items = model.get_action_items(
        "demo",
        selected_ids,
        selected_entity_type,
        LoadersGrouping.UNGROUPED,
    )
    return next(
        item for item in items if item.data["loader"] == loader.__name__
    )


def _trigger(model, item, selected_ids, selected_entity_type):
    model.trigger_action_item(
        identifier=LOADER_PLUGIN_ID,
        project_name="demo",
        selected_ids=selected_ids,
        selected_entity_type=selected_entity_type,
        data=item.data,
        options={},
        form_values={},
        alternative_identifier=None,
    )


def _open_menu_and_trigger(
    model, monkeypatch, loader, selected_ids, selected_entity_type
):
    item = _get_menu_item(
        model, monkeypatch, loader, selected_ids, selected_entity_type
    )
    _trigger(model, item, selected_ids, selected_entity_type)


@pytest.mark.parametrize(
    "selected_entity_type, selected_ids, expected",
    [
        # A representation loader on selected versions, like Nuke's
        (
            "version",
            ["version3", "version1", "version2"],
            ["repre3", "repre1", "repre2"],
        ),
        (
            "representation",
            ["repre2", "repre3", "repre1"],
            ["repre2", "repre3", "repre1"],
        ),
    ],
)
def test_repre_loader_runs_in_selection_order(
    server, model, monkeypatch, selected_entity_type, selected_ids, expected
):
    loaded = []
    monkeypatch.setattr(
        actions_module,
        "load_with_repre_context",
        lambda loader, context, options=None: loaded.append(
            context["representation"]["id"]
        ),
    )

    _open_menu_and_trigger(
        model, monkeypatch, _ImageLoader, selected_ids, selected_entity_type
    )

    assert loaded == expected


def test_version_loader_runs_in_selection_order(server, model, monkeypatch):
    loaded = []
    monkeypatch.setattr(
        actions_module,
        "load_with_product_context",
        lambda loader, context, options=None: loaded.append(
            context["version"]["id"]
        ),
    )
    selected_ids = ["version3", "version1", "version2"]

    _open_menu_and_trigger(
        model, monkeypatch, _ProductLoader, selected_ids, "version"
    )

    assert loaded == selected_ids


@pytest.mark.parametrize(
    "loader, selected_entity_type, selected_ids",
    [
        (_ImageLoader, "version", ["version3", "version1"]),
        (_ImageLoader, "representation", ["repre3", "repre1"]),
        (_ProductLoader, "version", ["version3", "version1"]),
    ],
)
def test_loader_uses_the_entities_of_the_menu(
    server, model, monkeypatch, loader, selected_entity_type, selected_ids
):
    for func_name in ("load_with_repre_context", "load_with_product_context"):
        monkeypatch.setattr(actions_module, func_name, Mock())
    item = _get_menu_item(
        model, monkeypatch, loader, selected_ids, selected_entity_type
    )
    server.clear()

    _trigger(model, item, selected_ids, selected_entity_type)

    assert server == []


def test_loader_action_gets_the_selection_in_order(
    server, model, monkeypatch
):
    executed = {}

    def _execute_action(identifier, selection, **kwargs):
        executed["selected_ids"] = selection.selected_ids
        executed["version_ids"] = [
            version["id"]
            for version in selection.get_selected_version_entities()
        ]

    monkeypatch.setattr(
        model._loader_actions, "execute_action", _execute_action
    )
    selected_ids = ["version3", "version1", "version2"]

    model.trigger_action_item(
        identifier="core.export-otio",
        project_name="demo",
        selected_ids=selected_ids,
        selected_entity_type="version",
        data=None,
        options={},
        form_values={},
        alternative_identifier=None,
    )

    assert executed == {
        "selected_ids": selected_ids,
        "version_ids": selected_ids,
    }


@pytest.mark.parametrize(
    "loader, load_func_name, selected_entity_type, selected_ids",
    [
        (_ImageLoader, "load_with_repre_context", "version", ["version1"]),
        (
            _ImageLoader,
            "load_with_repre_context",
            "representation",
            ["repre1"],
        ),
        (_ProductLoader, "load_with_product_context", "version", ["version1"]),
    ],
)
def test_loader_editing_its_context_does_not_change_the_cache(
    server,
    model,
    monkeypatch,
    loader,
    load_func_name,
    selected_entity_type,
    selected_ids,
):
    seen_versions = []

    def _load(loader, context, options=None):
        seen_versions.append(dict(context["version"]))
        context["version"]["version"] += 10
        context["product"]["name"] = "edited"

    monkeypatch.setattr(actions_module, load_func_name, _load)
    item = _get_menu_item(
        model, monkeypatch, loader, selected_ids, selected_entity_type
    )

    for _ in range(2):
        _trigger(model, item, selected_ids, selected_entity_type)

    assert [version["version"] for version in seen_versions] == [1, 1]
    version_contexts, _ = model._contexts_for_versions("demo", ["version1"])
    assert version_contexts["version1"]["version"]["version"] == 1
    assert version_contexts["version1"]["product"]["name"] == "plateMain"


def test_loader_action_uses_the_settings_and_entities_of_the_menu(
    server, model, monkeypatch
):
    settings = {"core": {}}
    model._controller.get_project_settings.return_value = settings
    selections = []
    monkeypatch.setattr(
        model._loader_actions,
        "get_action_items",
        lambda selection: selections.append(selection) or [],
    )
    executed = {}

    def _execute_action(identifier, selection, **kwargs):
        executed["settings"] = selection.get_project_settings()
        repres = selection.entities.get_versions_representations(
            selection.selected_ids
        )
        executed["repre_ids"] = [repre["id"] for repre in repres]
        # Actions may change entities, e.g. export OTIO
        repres[0]["name"] = "edited"

    monkeypatch.setattr(
        model._loader_actions, "execute_action", _execute_action
    )
    selected_ids = ["version3", "version1"]
    model.get_action_items(
        "demo", selected_ids, "version", LoadersGrouping.UNGROUPED
    )
    server.clear()

    model.trigger_action_item(
        identifier="core.open-file",
        project_name="demo",
        selected_ids=selected_ids,
        selected_entity_type="version",
        data=None,
        options={},
        form_values={},
        alternative_identifier=None,
    )

    assert selections[0].get_project_settings() is settings
    assert executed == {
        "settings": settings,
        "repre_ids": ["repre3", "repre1"],
    }
    assert server == []
    _, repre_contexts = model._contexts_for_versions("demo", ["version3"])
    assert repre_contexts["repre3"]["representation"]["name"] == "exr"
