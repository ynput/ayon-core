"""Dedicated page for opening or building from the workfile template."""

from __future__ import annotations

from typing import Optional

from qtpy import QtCore, QtWidgets

from ayon_core.ui.components import AYButton, AYContainer, AYLabel

from ..abstract import BuildContextItem


class TemplateBuildPage(AYContainer):
    """Build page with context switcher, template actions, and cleanup."""

    context_change_requested = QtCore.Signal()
    context_reset_requested = QtCore.Signal()
    open_template_requested = QtCore.Signal()
    build_from_template_requested = QtCore.Signal()
    remove_loaded_assets_requested = QtCore.Signal()

    def __init__(self, parent: Optional[QtWidgets.QWidget] = None):
        super().__init__(
            parent,
            layout=AYContainer.Layout.VBox,
            layout_margin=24,
            layout_spacing=0,
        )

        card = AYContainer(
            self,
            layout=AYContainer.Layout.VBox,
            layout_margin=0,
            layout_spacing=16,
        )
        card.setMinimumWidth(560)
        card.setMaximumWidth(680)

        header_row = AYContainer(
            card,
            layout=AYContainer.Layout.HBox,
            layout_spacing=10,
        )
        header_icon = AYLabel(parent=header_row, icon="build", icon_size=24)
        header_text = AYContainer(
            header_row,
            layout=AYContainer.Layout.VBox,
            layout_spacing=4,
        )
        header_text.setSizePolicy(
            QtWidgets.QSizePolicy.Expanding,
            QtWidgets.QSizePolicy.Minimum,
        )
        title_label = AYLabel(
            "Workfile Template Build",
            parent=header_text,
            bold=True,
            rel_text_size=4,
        )
        subtitle_label = AYLabel(
            (
                "Switch context (folder and task types), open or build from"
                " the workfile template, or remove loaded assets."
            ),
            parent=header_text,
            dim=True,
        )
        subtitle_label.setWordWrap(True)
        subtitle_label.setSizePolicy(
            QtWidgets.QSizePolicy.Expanding,
            QtWidgets.QSizePolicy.Minimum,
        )
        header_text.add_widget(title_label)
        header_text.add_widget(subtitle_label)
        header_row.add_widget(header_icon, alignment=QtCore.Qt.AlignTop)
        header_row.add_widget(header_text, stretch=1)

        details = AYContainer(
            card,
            layout=AYContainer.Layout.VBox,
            layout_spacing=8,
        )
        context_caption = AYLabel("Context", parent=details, dim=True)
        context_row = AYContainer(
            details,
            layout=AYContainer.Layout.HBox,
            layout_spacing=8,
        )
        context_info = AYContainer(
            context_row,
            layout=AYContainer.Layout.VBox,
            layout_spacing=2,
        )
        context_value_label = AYLabel("", parent=context_info, bold=True)
        context_value_label.setWordWrap(True)
        context_types_label = AYLabel("", parent=context_info, dim=True)
        context_types_label.setWordWrap(True)
        context_info.add_widget(context_value_label)
        context_info.add_widget(context_types_label)

        change_context_btn = AYButton(
            "Change Context",
            parent=context_row,
            variant=AYButton.Variants.Surface,
            icon="folder",
            tooltip="Choose a different folder and task context.",
        )
        reset_context_btn = AYButton(
            "Reset",
            parent=context_row,
            variant=AYButton.Variants.Surface,
            icon="undo",
            tooltip="Reset back to the scene context.",
        )
        reset_context_btn.setVisible(False)
        context_row.add_widget(context_info, stretch=1)
        context_row.add_widget(change_context_btn)
        context_row.add_widget(reset_context_btn)

        template_caption = AYLabel("Template file", parent=details, dim=True)
        template_path_label = AYLabel("", parent=details)
        template_path_label.setWordWrap(True)
        template_path_label.setTextInteractionFlags(
            QtCore.Qt.TextSelectableByMouse
        )

        loaded_caption = AYLabel("Loaded assets", parent=details, dim=True)
        loaded_assets_label = AYLabel("", parent=details)

        details.add_widget(context_caption)
        details.add_widget(context_row)
        details.layout().addSpacing(4)
        details.add_widget(template_caption)
        details.add_widget(template_path_label)
        details.layout().addSpacing(4)
        details.add_widget(loaded_caption)
        details.add_widget(loaded_assets_label)

        actions_row = AYContainer(
            card,
            layout=AYContainer.Layout.HBox,
            layout_spacing=8,
        )
        open_template_btn = AYButton(
            "Open Template",
            parent=actions_row,
            variant=AYButton.Variants.Surface,
            icon="description",
            tooltip=(
                "Open the template file set in settings for the context."
                " Unsaved changes in the scene are lost."
            ),
        )
        build_template_btn = AYButton(
            "Build from Template",
            parent=actions_row,
            variant=AYButton.Variants.Filled,
            icon="build",
            tooltip=(
                "Import the template set in settings into the current scene"
                " and populate its placeholders."
            ),
        )
        remove_loaded_btn = AYButton(
            "Remove All Loaded Assets",
            parent=actions_row,
            variant=AYButton.Variants.Surface,
            icon="delete",
            tooltip="Remove all loaded containers from the current scene.",
        )
        actions_row.add_widget(open_template_btn)
        actions_row.add_widget(build_template_btn)
        actions_row.add_widget(remove_loaded_btn)
        actions_row.addStretch(1)

        card.add_widget(header_row)
        card.add_widget(details)
        card.add_widget(actions_row)

        center_row = AYContainer(
            self,
            layout=AYContainer.Layout.HBox,
            layout_margin=0,
            layout_spacing=0,
        )
        center_row.addStretch(1)
        center_row.add_widget(card, stretch=1)
        center_row.addStretch(1)

        self.layout().addStretch(1)
        self.add_widget(center_row)
        self.layout().addStretch(2)

        change_context_btn.clicked.connect(self.context_change_requested)
        reset_context_btn.clicked.connect(self.context_reset_requested)
        open_template_btn.clicked.connect(self.open_template_requested)
        build_template_btn.clicked.connect(
            self.build_from_template_requested
        )
        remove_loaded_btn.clicked.connect(self.remove_loaded_assets_requested)

        self._context_value_label = context_value_label
        self._context_types_label = context_types_label
        self._change_context_btn = change_context_btn
        self._reset_context_btn = reset_context_btn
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
        self._reset_context_btn.setVisible(context_item.is_override)

        type_parts = []
        if context_item.folder_type:
            type_parts.append(f"Folder type: {context_item.folder_type}")
        if context_item.task_type:
            type_parts.append(f"Task type: {context_item.task_type}")
        self._context_types_label.setText(" \u00b7 ".join(type_parts))
        self._context_types_label.setVisible(bool(type_parts))

    def set_context_enabled(self, enabled: bool) -> None:
        """Allow choosing a different build context on the Build page."""
        self._change_context_btn.setEnabled(enabled)
        self._reset_context_btn.setEnabled(enabled)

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
            suffix = "\n\n{}".format(template_path)
            self._open_template_btn.setToolTip(
                self._open_template_tooltip + suffix
            )
            self._build_template_btn.setToolTip(
                self._build_template_tooltip + suffix
            )
            return

        reason = (
            'No template is set in settings for the context.'
        )
        self._template_path_label.setText(reason)
        self._open_template_btn.setToolTip(
            "{}\n{}".format(reason, self._open_template_tooltip)
        )
        self._build_template_btn.setToolTip(
            "{}\n{}".format(reason, self._build_template_tooltip)
        )
