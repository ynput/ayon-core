"""Dedicated page for opening or building from the workfile template."""

from __future__ import annotations

from typing import Optional

from qtpy import QtCore, QtWidgets

from ayon_core.ui.components import AYButton, AYContainer, AYLabel

from ..abstract import BuildContextItem


class TemplateBuildPage(AYContainer):
    """Page with template info and Open / Build from Template actions.

    Signals:
        open_template_requested: User wants to open the template file.
        build_from_template_requested: User wants to import the template
            into the current scene and populate its placeholders.

    """

    open_template_requested = QtCore.Signal()
    build_from_template_requested = QtCore.Signal()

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
        card.setMaximumWidth(640)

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
        title_label = AYLabel(
            "Workfile Template Build",
            parent=header_text,
            bold=True,
            rel_text_size=4,
        )
        subtitle_label = AYLabel(
            (
                "Open the configured template file to edit it, or build"
                " the current scene from the template."
            ),
            parent=header_text,
            dim=True,
        )
        subtitle_label.setWordWrap(True)
        header_text.add_widget(title_label)
        header_text.add_widget(subtitle_label)
        header_row.add_widget(header_icon, alignment=QtCore.Qt.AlignTop)
        header_row.add_widget(header_text, stretch=1)

        details = AYContainer(
            card,
            layout=AYContainer.Layout.VBox,
            layout_spacing=10,
        )
        context_caption = AYLabel("Context", parent=details, dim=True)
        context_value_label = AYLabel("", parent=details, bold=True)
        context_value_label.setWordWrap(True)

        template_caption = AYLabel("Template file", parent=details, dim=True)
        template_path_label = AYLabel("", parent=details)
        template_path_label.setWordWrap(True)
        template_path_label.setTextInteractionFlags(
            QtCore.Qt.TextSelectableByMouse
        )

        details.add_widget(context_caption)
        details.add_widget(context_value_label)
        details.layout().addSpacing(4)
        details.add_widget(template_caption)
        details.add_widget(template_path_label)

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
                "Open the template file set in settings for the test"
                " context. Unsaved changes in the scene are lost."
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
        actions_row.add_widget(open_template_btn)
        actions_row.add_widget(build_template_btn)
        actions_row.addStretch(1)

        card.add_widget(header_row)
        card.add_widget(details)
        card.add_widget(actions_row)

        self.layout().addStretch(1)
        self.layout().addWidget(card, 0, QtCore.Qt.AlignHCenter)
        self.layout().addStretch(2)

        open_template_btn.clicked.connect(self.open_template_requested)
        build_template_btn.clicked.connect(
            self.build_from_template_requested
        )

        self._context_value_label = context_value_label
        self._template_path_label = template_path_label
        self._open_template_btn = open_template_btn
        self._build_template_btn = build_template_btn
        self._template_actions = (open_template_btn, build_template_btn)
        self._open_template_tooltip = open_template_btn.toolTip()
        self._build_template_tooltip = build_template_btn.toolTip()

    def set_build_context(self, context_item: BuildContextItem) -> None:
        """Show the active context used to resolve the template."""
        label = context_item.label
        if context_item.is_override:
            label = "{} (override)".format(label)
        self._context_value_label.setText(label)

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
