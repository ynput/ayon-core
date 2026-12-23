"""Helpers shared by the widgets of the tool."""

from __future__ import annotations

from typing import Any, Optional

from qtpy import QtGui

from ayon_core.style import get_default_tools_icon_color
from ayon_core.tools.utils import get_qt_icon
from ayon_core.ui.style_types import get_ayon_style

# Horizontal padding inside of a cell, matches column header alignment
CELL_PADDING = 8
COLUMN_PADDING = 2 * CELL_PADDING

# AYON style palette tokens used by the tool
PRIMARY_COLOR = "--md-sys-color-primary-dark"
ON_PRIMARY_COLOR = "--md-sys-color-on-primary-dark"
ON_SURFACE_COLOR = "--md-sys-color-on-surface-dark"
OUTLINE_COLOR = "--md-sys-color-outline-dark"
PANEL_COLOR = "--md-sys-color-background-dark"
INPUT_COLOR = "--md-sys-color-surface-container-low-dark"
DIVIDER_COLOR = "--md-sys-color-surface-container-high-dark"
HIGHEST_SURFACE_COLOR = "--md-sys-color-surface-container-highest-dark"
WARNING_COLOR_TOKEN = "--md-sys-color-warning-dark"

_FALLBACK_COLORS = {
    PRIMARY_COLOR: "#8fceff",
    ON_PRIMARY_COLOR: "#00344f",
    ON_SURFACE_COLOR: "#f4f5f5",
    OUTLINE_COLOR: "#8b9198",
    PANEL_COLOR: "#252a31",
    INPUT_COLOR: "#1c2026",
    DIVIDER_COLOR: "#353b46",
    HIGHEST_SURFACE_COLOR: "#424a57",
    WARNING_COLOR_TOKEN: "#ffc671",
}

DEFAULT_PLACEHOLDER_ICON = {
    "type": "material-symbols",
    "name": "extension",
    "color": get_default_tools_icon_color(),
}
CREATE_ICON = "add"
DELETE_ICON = "delete"
RUN_ICON = "play_arrow"
SELECT_ICON = "my_location"
REFRESH_ICON = "refresh"


def get_palette_color(token: str) -> str:
    """Return color from the AYON style palette as HTML hex string."""
    color = get_ayon_style().model.palette().get(token)
    if color:
        return color
    return _FALLBACK_COLORS.get(token, "#ffffff")


def get_warning_color() -> str:
    """Warning color resolved lazily so importing does not create Qt style."""
    return get_palette_color(WARNING_COLOR_TOKEN)


def get_placeholder_icon(
    icon_def: Optional[dict[str, Any]]
) -> Optional[QtGui.QIcon]:
    """Return QIcon for a placeholder plugin, falling back to default."""
    icon = None
    if icon_def:
        icon = get_qt_icon(icon_def, default=None)
    if icon is None:
        icon = get_qt_icon(DEFAULT_PLACEHOLDER_ICON, default=None)
    return icon


def get_action_icon(icon_name: str) -> Optional[QtGui.QIcon]:
    """Return material symbols QIcon for menus and action buttons."""
    return get_qt_icon(
        {
            "type": "material-symbols",
            "name": icon_name,
            "color": get_default_tools_icon_color(),
        },
        default=None,
    )
