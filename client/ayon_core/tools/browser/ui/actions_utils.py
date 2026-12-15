from __future__ import annotations

import uuid
from typing import Any

from qtpy import QtWidgets, QtCore

from ayon_core.lib.attribute_definitions import AbstractAttrDef
from ayon_core.lib.icon_definitions import MaterialSymbolsIcon
from ayon_core.tools.attribute_defs import AttributeDefinitionsDialog
from ayon_core.tools.utils.widgets import OptionDialog
from ayon_core.tools.utils import get_qt_icon
from ayon_core.tools.browser.abstract import ActionItem
from ayon_core.tools.browser.models.actions import LOADER_PLUGIN_ID
from ayon_core.ui.components import (
    AYOptionalAction,
    AYOptionalMenu,
    AYOptionBoxItem,
)


def sort_indexes_by_view_order(
    indexes: list[QtCore.QModelIndex],
) -> list[QtCore.QModelIndex]:
    """Sort indexes top to bottom, as the view lists them.

    Selection models return indexes in the order they were selected.

    Args:
        indexes: Indexes of one model.

    Returns:
        Sorted indexes.
    """
    def _get_row_path(index: QtCore.QModelIndex) -> list[int]:
        row_path = []
        while index.isValid():
            row_path.append(index.row())
            index = index.parent()
        row_path.reverse()
        return row_path

    return sorted(indexes, key=_get_row_path)


def _actions_sorter(item: tuple[ActionItem, str, str]):
    """Sort the Loaders by their order and then their name.

    Returns:
        tuple[int, str]: Sort keys.

    """
    action_item, group_label, label = item
    if group_label is None:
        group_label = label
        label = ""
    return action_item.order, group_label, label


def _get_group_key(action_item: ActionItem) -> tuple[str, str | None]:
    """Key of the submenu an action item with a group label belongs to.

    Loader plugins sharing a label each get a submenu of their own, at the
    position of their own order.
    """
    loader_identifier = None
    if action_item.identifier == LOADER_PLUGIN_ID:
        loader_identifier = action_item.data["loader"]
    return action_item.group_label, loader_identifier


def show_actions_menu(
    action_items: list[ActionItem],
    global_point: QtCore.QPoint,
    one_item_selected: bool,
    parent: QtWidgets.QWidget,
) -> tuple[ActionItem | None, dict[str, Any] | None, str | None]:
    """Show actions menu and let user pick an action.

    Returns:
        tuple[ActionItem | None, dict[str, Any] | None, str | None]: Selected
            action item, option values ('None' if options dialog was
            cancelled) and identifier of alternative launch used to
            launch the action.

    """
    selected_action_item = None
    selected_options = None
    alternative_identifier = None

    if not action_items:
        menu = AYOptionalMenu(parent)
        action = _get_no_loader_action(menu, one_item_selected)
        menu.addAction(action)
        menu.exec_(global_point)
        return selected_action_item, selected_options, alternative_identifier

    menu = AYOptionalMenu(parent)

    action_items_with_labels = []
    for action_item in action_items:
        action_items_with_labels.append(
            (action_item, action_item.group_label, action_item.label)
        )

    group_menu_by_key = {}
    action_items_by_id = {}
    # Action and identifier of clicked option box
    option_action = [None, None]
    for item in sorted(action_items_with_labels, key=_actions_sorter):
        action_item, _, _ = item
        item_id = uuid.uuid4().hex
        action_items_by_id[item_id] = action_item
        icon = get_qt_icon(action_item.icon)
        option_boxes = [
            AYOptionBoxItem(
                identifier=alternative.identifier,
                icon=get_qt_icon(alternative.icon),
                tooltip=alternative.tooltip,
            )
            for alternative in action_item.alternative_launch_items
        ]
        action = AYOptionalAction(
            label=action_item.label,
            icon_name=icon,
            parent=menu,
            option_boxes=option_boxes,
        )
        if option_boxes:
            action.option_box_clicked.connect(
                lambda identifier, action=action: _select_option_action(
                    action,
                    identifier,
                    option_action,
                )
            )

        tip = action_item.tooltip
        if tip:
            action.setToolTip(tip)
            action.setStatusTip(tip)

        action.setData(item_id)

        group_label = action_item.group_label
        if group_label:
            group_key = _get_group_key(action_item)
            group_menu = group_menu_by_key.get(group_key)
            if group_menu is None:
                group_menu = AYOptionalMenu(group_label, parent=menu)
                if icon is not None:
                    group_menu.setIcon(icon)
                menu.addMenu(group_menu)
                group_menu_by_key[group_key] = group_menu
            group_menu.addAction(action)
        else:
            menu.addAction(action)

    action = menu.exec_(global_point)
    if action is None:
        action, alternative_identifier = option_action

    if action is not None:
        item_id = action.data()
        selected_action_item = action_items_by_id.get(item_id)

    if selected_action_item is not None:
        selected_options = _get_options(
            action, selected_action_item, alternative_identifier, parent
        )

    return selected_action_item, selected_options, alternative_identifier


def _select_option_action(
    action, identifier: str | None, output: list
) -> None:
    """Record which action's option button triggered the menu."""
    output[0] = action
    output[1] = identifier


def _get_options(action, action_item, alternative_identifier, parent):
    """Provides dialog to select value from loader provided options.

    Loader can provide static or dynamically created options based on
    AttributeDefinitions, and for backwards compatibility qargparse.

    Args:
        action (OptionalAction) - Action object in menu.
        action_item (ActionItem) - Action item with context information.
        alternative_identifier (str | None) - Identifier of alternative launch
            used to launch the action.
        parent (QtCore.QObject) - Parent object for dialog.

    Returns:
        Union[dict[str, Any], None]: Selected value from attributes or
            'None' if dialog was cancelled.
    """

    # Pop option dialog
    options = action_item.options
    if alternative_identifier is None or not options:
        return {}

    # Grouped items only have the representation name as label
    dialog_title = action_item.label
    if action_item.group_label:
        dialog_title = f"{action_item.group_label} ({dialog_title})"
    dialog_title += " Options"
    if isinstance(options[0], AbstractAttrDef):
        qargparse_options = False
        dialog = AttributeDefinitionsDialog(
            options, title=dialog_title, parent=parent
        )
    else:
        qargparse_options = True
        dialog = OptionDialog(parent)
        dialog.create(options)
        dialog.setWindowTitle(dialog_title)

    if not dialog.exec_():
        return None

    # Get option
    if qargparse_options:
        return dialog.parse()
    return dialog.get_values()


def _get_no_loader_action(menu, one_item_selected):
    """Creates dummy no loader option in 'menu'"""

    if one_item_selected:
        submsg = "this version."
    else:
        submsg = "your selection."
    msg = "No compatible loaders for {}".format(submsg)
    icon = get_qt_icon(MaterialSymbolsIcon("error", color="#ff3300"))
    return QtWidgets.QAction(icon, ("*" + msg), menu)
