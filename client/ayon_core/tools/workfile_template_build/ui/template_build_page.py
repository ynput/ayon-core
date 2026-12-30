"""Dedicated page for opening or building from the workfile template."""

from __future__ import annotations

from typing import Optional

from qtpy import QtCore, QtWidgets

from ayon_core.ui.components import AYButton, AYContainer, AYLabel

from ..abstract import BuildContextItem
from .utils import DIVIDER_COLOR, get_palette_color


def _make_divider(parent: QtWidgets.QWidget) -> QtWidgets.QWidget:
    divider = QtWidgets.QWidget(parent)
    divider.setFixedHeight(1)
    divider.setStyleSheet(f"background: {get_palette_color(DIVIDER_COLOR)};")
    return divider


class TemplateBuildPage(AYContainer):
    """Publisher-style Build page with grouped actions and details."""

    open_template_requested = QtCore.Signal()
    build_from_template_requested = QtCore.Signal()
    remove_loaded_assets_requested = QtCore.Signal()

    def __init__(self, parent: Optional[QtWidgets.QWidget] = None):
        super().__init__(
            parent,
            layout=AYContainer.Layout.HBox,
            layout_margin=10,
            layout_spacing=12,
        )

        # --- Left column: Grouped actions ---
        actions_panel = AYContainer(
            self,
            layout=AYContainer.Layout.VBox,
            variant=AYContainer.Variants.Low,
            layout_margin=14,
            layout_spacing=10,
        )
        actions_panel.setMinimumWidth(230)
        actions_panel.setMaximumWidth(280)

        actions_title = AYLabel("Actions", parent=actions_panel, bold=True)
        actions_hint = AYLabel(
            "Open or build from the configured template, or clean loaded"
            " assets.",
            parent=actions_panel,
            dim=True,
            flexible=True,
        )
        actions_hint.setWordWrap(True)

        build_template_btn = AYButton(
            "Build from Template",
            parent=actions_panel,
            variant=AYButton.Variants.Filled,
            icon="build",
            tooltip=(
                "Import the template set in settings into the current scene"
                " and populate its placeholders."
            ),
        )
        open_template_btn = AYButton(
            "Open Template",
            parent=actions_panel,
            variant=AYButton.Variants.Surface,
            icon="description",
            tooltip=(
                "Open the template file set in settings for the context."
                " Unsaved changes in the scene are lost."
            ),
        )
        remove_loaded_btn = AYButton(
            "Remove All Loaded Assets",
            parent=actions_panel,
            variant=AYButton.Variants.Surface,
            icon="delete",
            tooltip="Remove all loaded containers from the current scene.",
        )

        actions_panel.add_widget(actions_title)
        actions_panel.add_widget(actions_hint)
        actions_panel.layout().addSpacing(2)
        actions_panel.add_widget(build_template_btn)
        actions_panel.add_widget(open_template_btn)
        actions_panel.add_widget(_make_divider(actions_panel))
        actions_panel.add_widget(remove_loaded_btn)
        actions_panel.addStretch(1)

        # --- Right column: Intro and status details ---
        info_column = AYContainer(
            self,
            layout=AYContainer.Layout.VBox,
            layout_margin=0,
            layout_spacing=10,
        )

        intro_card = AYContainer(
            info_column,
            layout=AYContainer.Layout.VBox,
            variant=AYContainer.Variants.Low,
            layout_margin=14,
            layout_spacing=6,
        )
        header_row = AYContainer(
            intro_card,
            layout=AYContainer.Layout.HBox,
            layout_spacing=10,
        )
        header_icon = AYLabel(parent=header_row, icon="build", icon_size=22)
        title_label = AYLabel(
            "Workfile Template Build",
            parent=header_row,
            bold=True,
            rel_text_size=3,
        )
        header_row.add_widget(header_icon, alignment=QtCore.Qt.AlignVCenter)
        header_row.add_widget(title_label, stretch=1)

        subtitle_label = AYLabel(
            (
                "Open the template workfile for the active context, build the"
                " scene from it, or clean up loaded assets. Use the context"
                " selector in the top bar to preview or build for a different"
                " folder or task."
            ),
            parent=intro_card,
            dim=True,
            flexible=True,
        )
        subtitle_label.setWordWrap(True)
        intro_card.add_widget(header_row)
        intro_card.add_widget(subtitle_label)

        details_card = AYContainer(
            info_column,
            layout=AYContainer.Layout.VBox,
            variant=AYContainer.Variants.Low,
            layout_margin=14,
            layout_spacing=10,
        )

        context_section = AYContainer(
            details_card,
            layout=AYContainer.Layout.VBox,
            layout_spacing=2,
        )
        context_caption = AYLabel(
            "Context", parent=context_section, dim=True
        )
        context_value_label = AYLabel(
            "", parent=context_section, bold=True, flexible=True
        )
        context_value_label.setWordWrap(True)
        context_types_label = AYLabel(
            "", parent=context_section, dim=True, flexible=True
        )
        context_types_label.setWordWrap(True)
        context_section.add_widget(context_caption)
        context_section.add_widget(context_value_label)
        context_section.add_widget(context_types_label)

        template_section = AYContainer(
            details_card,
            layout=AYContainer.Layout.VBox,
            layout_spacing=2,
        )
        template_caption = AYLabel(
            "Template file", parent=template_section, dim=True
        )
        template_path_label = AYLabel(
            "",
            parent=template_section,
            elide_mode=QtCore.Qt.ElideMiddle,
            copy_text=True,
        )
        template_section.add_widget(template_caption)
        template_section.add_widget(template_path_label)

        loaded_section = AYContainer(
            details_card,
            layout=AYContainer.Layout.VBox,
            layout_spacing=2,
        )
        loaded_caption = AYLabel(
            "Loaded assets", parent=loaded_section, dim=True
        )
        loaded_assets_label = AYLabel(
            "", parent=loaded_section, flexible=True
        )
        loaded_assets_label.setWordWrap(True)
        loaded_section.add_widget(loaded_caption)
        loaded_section.add_widget(loaded_assets_label)

        details_card.add_widget(context_section)
        details_card.add_widget(_make_divider(details_card))
        details_card.add_widget(template_section)
        details_card.add_widget(_make_divider(details_card))
        details_card.add_widget(loaded_section)

        info_column.add_widget(intro_card)
        info_column.add_widget(details_card)
        info_column.addStretch(1)

        self.add_widget(actions_panel)
        self.add_widget(info_column, stretch=1)

        open_template_btn.clicked.connect(self.open_template_requested)
        build_template_btn.clicked.connect(
            self.build_from_template_requested
        )
        remove_loaded_btn.clicked.connect(self.remove_loaded_assets_requested)

        self._context_value_label = context_value_label
        self._context_types_label = context_types_label
        self._template_path_label = template_path_label
        self._loaded_assets_label = loaded_assets_label
        self._open_template_btn = open_template_btn
        self._build_template_btn = build_template_btn
        self._remove_loaded_btn = remove_loaded_btn
        self._template_actions = (open_template_btn, build_template_btn)
        self._open_template_tooltip = open_template_btn.toolTip()
        self._build_template_tooltip = build_template_btn.toolTip()

    def set_build_context(self, context_item: BuildContextItem) -> None:
        """Show the active context, folder type, and task type."""
        label = context_item.label
        if context_item.is_override:
            label = "{} (override)".format(label)
        self._context_value_label.setText(label)

        type_parts = []
        if context_item.folder_type:
            type_parts.append(f"Folder type: {context_item.folder_type}")
        if context_item.task_type:
            type_parts.append(f"Task type: {context_item.task_type}")
        self._context_types_label.setText(" \u00b7 ".join(type_parts))
        self._context_types_label.setVisible(bool(type_parts))

    def set_context_enabled(self, enabled: bool) -> None:
        """No-op kept for backward compatibility; context lives in top bar."""
        return None

    def set_loaded_assets_state(
        self, supported: bool, count: Optional[int] = None
    ) -> None:
        """Update loaded asset summary and Remove button availability."""
        if not supported:
            self._remove_loaded_btn.setEnabled(False)
            self._loaded_assets_label.setText(
                "Removing loaded assets is not supported in this host."
            )
            return
        if count is None:
            self._remove_loaded_btn.setEnabled(True)
            self._loaded_assets_label.setText("Ready to clean loaded assets.")
            return
        self._remove_loaded_btn.setEnabled(count > 0)
        suffix = "" if count == 1 else "s"
        self._loaded_assets_label.setText(
            f"{count} loaded asset{suffix} in the scene"
            if count > 0
            else "No loaded assets in the scene."
        )

    def set_template_path(self, template_path: Optional[str]) -> None:
        """Update template path display and action availability."""
        has_template = bool(template_path)
        for button in self._template_actions:
            button.setEnabled(has_template)

        if has_template:
            self._template_path_label.setText(template_path)
            self._template_path_label.setToolTip(template_path)
            suffix = "\n\n{}".format(template_path)
            self._open_template_btn.setToolTip(
                self._open_template_tooltip + suffix
            )
            self._build_template_btn.setToolTip(
                self._build_template_tooltip + suffix
            )
            return

        reason = "No template is set in settings for the context."
        self._template_path_label.setText(reason)
        self._template_path_label.setToolTip("")
        self._open_template_btn.setToolTip(
            "{}\n{}".format(reason, self._open_template_tooltip)
        )
        self._build_template_btn.setToolTip(
            "{}\n{}".format(reason, self._build_template_tooltip)
        )
