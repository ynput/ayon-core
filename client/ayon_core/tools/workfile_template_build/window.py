from __future__ import annotations

import typing
from typing import Any, Optional

from qtpy import QtWidgets

from ayon_core import style
from ayon_core.lib import Logger
from ayon_core.tools.attribute_defs import AttributeDefinitionsWidget

from .control import TemplateBuildController

if typing.TYPE_CHECKING:
    from .abstract import AbstractTemplateBuildController


class WorkfileBuildPlaceholderDialog(QtWidgets.QDialog):
    """Dialog to create or update placeholders of workfile template.

    Args:
        host (Any): Host integration, used if controller is not passed.
        builder (Any): Template builder, used if controller is not passed.
        parent (Optional[QtWidgets.QWidget]): Parent widget.
        controller (Optional[AbstractTemplateBuildController]): Controller,
            e.g. controller communicating with host via IPC.

    """
    def __init__(
        self,
        host: Any = None,
        builder: Any = None,
        parent: Optional[QtWidgets.QWidget] = None,
        controller: Optional[AbstractTemplateBuildController] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Workfile Placeholder Manager")

        if controller is None:
            controller = TemplateBuildController(host, builder)
        self._controller = controller

        self._log = None

        self._first_show = True
        self._first_refreshed = False

        self._update_mode = False
        self._last_selected_plugin = None

        plugins_combo = QtWidgets.QComboBox(self)

        content_widget = QtWidgets.QWidget(self)
        content_layout = QtWidgets.QVBoxLayout(content_widget)
        content_layout.setSpacing(6)
        content_layout.setContentsMargins(0, 0, 0, 0)

        btns_widget = QtWidgets.QWidget(self)
        create_btn = QtWidgets.QPushButton("Create", btns_widget)
        save_btn = QtWidgets.QPushButton("Save", btns_widget)
        close_btn = QtWidgets.QPushButton("Close", btns_widget)

        create_btn.setVisible(False)
        save_btn.setVisible(False)

        btns_layout = QtWidgets.QHBoxLayout(btns_widget)
        btns_layout.setContentsMargins(9, 9, 9, 9)
        btns_layout.setSpacing(6)
        btns_layout.addStretch(1)
        btns_layout.addWidget(create_btn, 0)
        btns_layout.addWidget(save_btn, 0)
        btns_layout.addWidget(close_btn, 0)

        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setContentsMargins(11, 11, 11, 11)
        main_layout.setSpacing(6)
        main_layout.addWidget(plugins_combo, 0)
        main_layout.addWidget(content_widget, 1)
        main_layout.addWidget(btns_widget, 0)

        create_btn.clicked.connect(self._on_create_click)
        save_btn.clicked.connect(self._on_save_click)
        close_btn.clicked.connect(self._on_close_click)
        plugins_combo.currentIndexChanged.connect(self._on_plugin_change)

        self._attr_defs_widget = None
        self._plugins_combo = plugins_combo

        self._content_widget = content_widget
        self._content_layout = content_layout

        self._create_btn = create_btn
        self._save_btn = save_btn
        self._close_btn = close_btn

    @property
    def log(self):
        if self._log is None:
            self._log = Logger.get_logger(self.__class__.__name__)
        return self._log

    def _clear_content_widget(self):
        self._attr_defs_widget = None
        while self._content_layout.count() > 0:
            item = self._content_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.setVisible(False)
                widget.deleteLater()

    def _add_message_to_content(self, message):
        msg_label = QtWidgets.QLabel(message, self._content_widget)
        self._content_layout.addWidget(msg_label, 0)
        self._content_layout.addStretch(1)

    def _get_host_label(self) -> str:
        return self._controller.get_host_name() or "NA"

    def refresh(self):
        """Refresh content based on mode and state of controller."""
        self._first_refreshed = True
        self._update_mode = self._controller.is_update_mode()

        self._clear_content_widget()

        if not self._controller.is_builder_available():
            self._add_message_to_content((
                "Host \"{}\" does not have implemented logic"
                " for template workfile build."
            ).format(self._get_host_label()))
            self._update_ui_visibility(False)
            return

        if self._update_mode:
            update_info = self._controller.get_update_item_info()
            if update_info is None:
                self._add_message_to_content((
                    "Nothing to update."
                    " (You maybe don't have selected placeholder.)"
                ))
                self._update_ui_visibility(False)
                return
            self._create_option_widgets(
                update_info["plugin_identifier"], update_info["data"]
            )
            self._update_ui_visibility(True)
            return

        plugin_items = self._controller.get_placeholder_plugin_items()
        if not plugin_items:
            self._add_message_to_content((
                "Host \"{}\" does not have implemented plugins"
                " for template workfile build."
            ).format(self._get_host_label()))
            self._update_ui_visibility(False)
            return

        last_selected_plugin = self._last_selected_plugin
        self._last_selected_plugin = None
        self._plugins_combo.blockSignals(True)
        self._plugins_combo.clear()
        for item in plugin_items:
            self._plugins_combo.addItem(item["label"], item["identifier"])

        index = self._plugins_combo.findData(last_selected_plugin)
        if index < 0:
            index = 0
        self._plugins_combo.setCurrentIndex(index)
        self._plugins_combo.blockSignals(False)
        self._on_plugin_change()

        self._update_ui_visibility(True)

    def set_create_mode(self):
        """Create new placeholders, controller must support modes."""
        self._controller.set_create_mode()
        self.refresh()

    def set_update_mode(self, update_item):
        """Update a placeholder, controller must support modes.

        Args:
            update_item (Optional[PlaceholderItem]): Placeholder to update.

        """
        self._controller.set_update_mode(update_item)
        self.refresh()

    def _create_option_widgets(self, plugin_identifier, options=None):
        self._clear_content_widget()
        try:
            attr_defs = self._controller.get_placeholder_options(
                plugin_identifier, options
            )
        except Exception as exc:
            self.log.warning("Failed to get options", exc_info=True)
            self._add_message_to_content(
                f"Failed to get placeholder options.\n{exc}"
            )
            return
        widget = AttributeDefinitionsWidget(attr_defs, self._content_widget)
        self._content_layout.addWidget(widget, 0)
        self._content_layout.addStretch(1)
        self._attr_defs_widget = widget
        self._last_selected_plugin = plugin_identifier

    def _update_ui_visibility(self, has_options):
        create_mode = not self._update_mode
        self._plugins_combo.setVisible(create_mode and has_options)
        self._save_btn.setVisible(not create_mode and has_options)
        self._create_btn.setVisible(create_mode and has_options)

    def _on_plugin_change(self):
        index = self._plugins_combo.currentIndex()
        plugin_identifier = self._plugins_combo.itemData(index)
        if plugin_identifier == self._last_selected_plugin:
            return

        self._create_option_widgets(plugin_identifier)

    def _show_error(self, exc):
        self.log.warning("Something went wrong", exc_info=True)
        QtWidgets.QMessageBox.critical(
            self, "Something went wrong", str(exc) or "Something went wrong"
        )

    def _on_save_click(self):
        if self._attr_defs_widget is None:
            return
        options = self._attr_defs_widget.current_value()
        try:
            self._controller.update_placeholder(options)
        except Exception as exc:
            self._show_error(exc)
            return
        self.accept()

    def _on_create_click(self):
        if self._attr_defs_widget is None:
            return
        options = self._attr_defs_widget.current_value()
        try:
            self._controller.create_placeholder(
                self._last_selected_plugin, options
            )
        except Exception as exc:
            self._show_error(exc)

    def _on_close_click(self):
        self.reject()

    def showEvent(self, event):
        super().showEvent(event)
        if not self._first_refreshed:
            self.refresh()

        if self._first_show:
            self._first_show = False
            self.setStyleSheet(style.load_stylesheet())
            self.resize(390, 450)
