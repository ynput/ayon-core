"""Switch dialog shows the icon of each loader it can switch to."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from qtpy import QtGui

from ayon_core.lib.icon_definitions import MaterialSymbolsIcon
from ayon_core.tools.sceneinventory.switch_dialog.dialog import (
    SwitchAssetDialog,
)
from ayon_core.tools.sceneinventory.switch_dialog.widgets import (
    ButtonWithMenu,
)


def _loader(icon, color=None):
    attrs = {"order": 0, "label": "Load", "icon": icon}
    if color is not None:
        attrs["color"] = color
    return type("StubLoader", (), attrs)


def _build_loader_action(accept_btn, loader):
    dialog = SimpleNamespace(
        _project_name="demo",
        _accept_btn=accept_btn,
        _get_current_output_repre_ids=lambda: set(),
        _get_loaders=lambda repre_ids, project_name: [loader],
        _on_action_clicked=lambda action: None,
    )
    SwitchAssetDialog._build_loaders_menu(dialog)
    (action,) = accept_btn._actions
    return action


@pytest.fixture
def accept_btn(qtbot):
    button = ButtonWithMenu()
    qtbot.addWidget(button)
    return button


def _opaque_colors(icon: QtGui.QIcon) -> set[str]:
    image = icon.pixmap(32, 32).toImage()
    return {
        image.pixelColor(x, y).name()
        for x in range(image.width())
        for y in range(image.height())
        if image.pixelColor(x, y).alpha() == 255
    }


@pytest.mark.parametrize(
    "loader, expected_color",
    [
        (_loader("download", color="#ff0000"), "#ff0000"),
        (_loader("download"), "#ffffff"),
        (_loader(MaterialSymbolsIcon("download", "#00ff00")), "#00ff00"),
        (
            _loader({
                "type": "material-symbols",
                "name": "download",
                "color": "#0000ff",
            }),
            "#0000ff",
        ),
    ],
    ids=["fa-name-color", "fa-name-default", "icon-base", "icon-dict"],
)
def test_loader_action_has_icon(accept_btn, loader, expected_color):
    action = _build_loader_action(accept_btn, loader)

    assert _opaque_colors(action.icon()) == {expected_color}


def test_loader_without_icon(accept_btn):
    action = _build_loader_action(accept_btn, _loader(None))

    assert action.icon().isNull()
