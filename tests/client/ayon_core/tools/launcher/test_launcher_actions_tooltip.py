"""Tests for webaction descriptions shown as launcher tooltips."""

from __future__ import annotations

from unittest.mock import Mock

from qtpy import QtCore

from ayon_core.tools.launcher.abstract import ActionItem
from ayon_core.tools.launcher.models import actions as actions_model
from ayon_core.tools.launcher.ui.actions_widget import ActionMenuPopupModel


def _webaction(identifier: str, description: str | None = None) -> dict:
    action = {
        "identifier": identifier,
        "label": identifier,
        "order": 0,
        "icon": None,
        "addonName": "demo",
        "addonVersion": "1.0.0",
    }
    if description is not None:
        action["description"] = description
    return action


def test_webaction_description_is_kept(monkeypatch):
    response = Mock(data={"actions": [
        _webaction("described", "Does the thing"),
        _webaction("plain"),
    ]})
    monkeypatch.setattr(
        actions_model.ayon_api, "post", Mock(return_value=response)
    )
    model = actions_model.ActionsModel(Mock())
    model._get_webaction_request_data = Mock(return_value={"entityIds": []})
    selection = Mock(project_name="demo", task_id=None)

    items = model._get_webactions(selection)

    assert [item.description for item in items] == ["Does the thing", None]


def _action_item(identifier: str, description: str | None) -> ActionItem:
    return ActionItem(
        action_type="webaction",
        identifier=identifier,
        order=0,
        suborder=0,
        label="Maya",
        variant_label=identifier,
        full_label=f"Maya {identifier}",
        icon=None,
        config_fields=[],
        description=description,
    )


def test_popup_tooltip_shows_description(qapp):
    model = ActionMenuPopupModel()
    model.set_action_items([
        _action_item("2026", "Launch Maya 2026"),
        _action_item("2027", None),
    ])

    tooltips = [
        model.index(row, 0).data(QtCore.Qt.ToolTipRole)
        for row in range(model.rowCount())
    ]
    assert tooltips == ["Maya 2026\nLaunch Maya 2026", "Maya 2027"]
