"""Bar with navigation tabs, opened workfile, and execute build action."""

from __future__ import annotations

from typing import Optional

from qtpy import QtCore, QtGui, QtWidgets

from ayon_core.ui.components import AYButton, AYContainer, AYLabel

from .constants import (
    BUILD_VIEW_PAGE,
    CREATE_VIEW_PAGE,
    SETTINGS_VIEW_PAGE,
)
from .utils import RUN_ICON


class ContextBarWidget(AYContainer):
    """Navigation tabs, opened workfile info, and execute build action.

    Signals:
        execute_build_requested: User wants to populate all placeholders.
        page_changed: User switched between Create, Settings, and Build.

    """
    execute_build_requested = QtCore.Signal()
    page_changed = QtCore.Signal(int)

    def __init__(
        self,
        margin: int,
        parent: Optional[QtWidgets.QWidget] = None,
    ):
        super().__init__(
            parent,
            layout=AYContainer.Layout.HBox,
            layout_margin=margin,
            layout_spacing=6,
        )

        icon_label = AYLabel(parent=self, icon="layers", icon_size=20)
        workfile_label = AYLabel(
            parent=self, bold=True, elide_mode=QtCore.Qt.ElideMiddle
        )
        host_label = AYLabel(parent=self, dim=True)

        execute_build_btn = AYButton(
            "Execute",
            parent=self,
            variant=AYButton.Variants.Surface,
            icon=RUN_ICON,
            tooltip=(
                "Execute: run every placeholder already in the open"
                " scene for the context."
            ),
        )
        execute_build_btn.setEnabled(False)
        create_page_btn = AYButton(
            "Create",
            parent=self,
            variant=AYButton.Variants.Nav,
            checkable=True,
            tooltip=(
                "Create placeholders from categories and default presets."
            ),
        )
        settings_page_btn = AYButton(
            "Settings",
            parent=self,
            variant=AYButton.Variants.Nav,
            checkable=True,
            tooltip="Adjust settings of created placeholders.",
        )
        build_page_btn = AYButton(
            "Build",
            parent=self,
            variant=AYButton.Variants.Nav,
            checkable=True,
            tooltip=(
                "Switch context, build from template, or clean loaded assets."
            ),
        )

        # Navigation tabs sit on the left beside the tool title like
        #   Publisher; execute sits on the right.
        tabs_widget = AYContainer(
            self,
            layout=AYContainer.Layout.HBox,
            layout_spacing=4,
        )
        tabs_widget.add_widget(create_page_btn)
        tabs_widget.add_widget(settings_page_btn)
        tabs_widget.add_widget(build_page_btn)

        self.add_widget(icon_label)
        self.add_widget(tabs_widget)
        self.layout().addSpacing(8)
        self.add_widget(workfile_label)
        self.add_widget(host_label)
        self.addStretch(1)
        self.add_widget(execute_build_btn)

        execute_build_btn.clicked.connect(self.execute_build_requested)
        create_page_btn.clicked.connect(
            lambda: self.page_changed.emit(CREATE_VIEW_PAGE)
        )
        settings_page_btn.clicked.connect(
            lambda: self.page_changed.emit(SETTINGS_VIEW_PAGE)
        )
        build_page_btn.clicked.connect(
            lambda: self.page_changed.emit(BUILD_VIEW_PAGE)
        )

        self._workfile_label = workfile_label
        self._host_label = host_label
        self._execute_build_btn = execute_build_btn
        self._execute_build_tooltip = execute_build_btn.toolTip()
        self._create_page_btn = create_page_btn
        self._settings_page_btn = settings_page_btn
        self._build_page_btn = build_page_btn
        self._placeholders_page_btn = settings_page_btn
        self._template_page_btn = build_page_btn

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:
        super().resizeEvent(event)
        self._update_responsive_state()

    def _update_responsive_state(self) -> None:
        """Drop secondary labels when the bar is narrow at this font scale."""
        scale = max(1.0, self.fontMetrics().height() / 14.0)
        self._host_label.setVisible(self.width() >= int(520 * scale))

    def set_workfile(
        self, workfile_name: Optional[str], host_name: str
    ) -> None:
        """Show the opened workfile.

        Args:
            workfile_name (Optional[str]): File name of the workfile. None
                when the scene is not saved.
            host_name (str): Name of the host.

        """
        text = workfile_name or "Unsaved scene"
        self._workfile_label.setText(text)
        self._workfile_label.setToolTip(text)
        self._host_label.setText(host_name)

    def set_execute_build_enabled(
        self, enabled: bool, reason: Optional[str] = None
    ) -> None:
        """Allow populating all placeholders.

        Args:
            enabled (bool): All placeholders can be run.
            reason (Optional[str]): Tooltip explaining why running is not
                possible.

        """
        self._execute_build_btn.setEnabled(enabled)
        self._execute_build_btn.setToolTip(
            reason or self._execute_build_tooltip
        )

    def set_current_page(self, page_index: int) -> None:
        """Update switcher tab highlights and page-specific actions."""
        self._create_page_btn.setChecked(page_index == CREATE_VIEW_PAGE)
        self._settings_page_btn.setChecked(page_index == SETTINGS_VIEW_PAGE)
        self._build_page_btn.setChecked(page_index == BUILD_VIEW_PAGE)
        self._execute_build_btn.setVisible(page_index != BUILD_VIEW_PAGE)
