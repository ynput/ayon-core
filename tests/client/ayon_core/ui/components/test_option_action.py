"""Visual regression tests for OptionalAction.

Snapshots capture three states of a ``QMenu`` containing actions
with and without option boxes:

  - ``00_initial``:          host button only (menu closed).
  - ``01_show_menu``:        menu open, no hover.
  - ``02_hover_action_body``: menu open, first action body highlighted.
  - ``03_hover_option_box``:  menu open, first action's option box highlighted.
"""

from __future__ import annotations

from ayon_core.style import load_stylesheet
from ayon_core.ui.components import (
    AYButton,
    AYMenu,
    AYOptionalAction,
    AYOptionalMenu,
)
from ayon_core.ui.style_types import get_ayon_style
from qtpy import QtCore, QtWidgets
from utils.composite_widget import CompositeWidget
from widget_test import WidgetTest


class OptionalMenuTest(WidgetTest):
    """Visual snapshots for OptionalMenu with OptionalAction items.

    The widget under test is a ``CompositeWidget`` that composes the host
    trigger button and the floating ``OptionalMenu`` into a single image.
    """

    size = (380, 80)
    tolerance = 0.0

    # ------------------------------------------------------------------
    # Build
    # ------------------------------------------------------------------

    def build(self) -> QtWidgets.QWidget:
        """Build the host widget and the menu, wrapped in a CompositeWidget.

        Returns:
            The root ``CompositeWidget`` for snapshot comparison.
        """
        self._menu = AYOptionalMenu()

        self._action_with_option = AYOptionalAction(
            "Open File",
            icon_name="folder_open",
            use_option=True,
            parent=self._menu,
        )
        action_no_option = AYOptionalAction(
            "Export",
            icon_name=None,
            use_option=False,
            parent=self._menu,
        )
        action_with_option2 = AYOptionalAction(
            "Run Process",
            icon_name=None,
            use_option=True,
            parent=self._menu,
        )
        self._menu.addAction(self._action_with_option)
        self._menu.addAction(action_no_option)
        self._menu.addAction(action_with_option2)

        self._trigger_btn = AYButton("Test Menu Options")
        self._root: CompositeWidget | None = None

        def _menu_pos() -> QtCore.QPoint:
            if self._root is None:
                return QtCore.QPoint(0, 0)
            return self._trigger_btn.mapTo(
                self._root,
                QtCore.QPoint(0, self._trigger_btn.height()),
            )

        root = CompositeWidget(widgets=[(self._menu, _menu_pos)])
        self._root = root

        layout = QtWidgets.QHBoxLayout(root)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(8)
        layout.addWidget(self._trigger_btn)
        layout.addStretch(1)

        return root

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _open_menu(self) -> None:
        """Show the menu and flush events so action widgets are created."""
        self._menu.show()
        QtWidgets.QApplication.processEvents()

    # ------------------------------------------------------------------
    # Steps
    # ------------------------------------------------------------------

    def show_menu(self) -> None:
        """Open the menu with no items highlighted."""
        self._open_menu()

    def hover_action_body(self) -> None:
        """Open the menu and highlight the first action's body."""
        assert self._qbot is not None
        self._open_menu()
        self._qbot.mouseMove(self._menu.actions()[0].widget)
        QtWidgets.QApplication.processEvents()

    def hover_option_box(self) -> None:
        """Open the menu and highlight the first action's option box."""
        assert self._qbot is not None
        self._open_menu()
        QtWidgets.QApplication.processEvents()
        widget = self._menu.actions()[0].widget
        self._qbot.mouseMove(widget, widget._option_rect().center())
        QtWidgets.QApplication.processEvents()

    def cleanup(self, step_name: str) -> None:
        """Hide the menu and clear hover state between steps.

        Args:
            step_name: Name of the completed step (unused).
        """
        self._menu.hide()
        QtWidgets.QApplication.processEvents()
        self._qbot.mouseMove(self._root, QtCore.QPoint(0, 0))
        QtWidgets.QApplication.processEvents()

    def steps(self) -> list:
        return [self.show_menu, self.hover_action_body, self.hover_option_box]


def test_optional_action_main_and_option_hit_regions(qtbot) -> None:
    menu = AYOptionalMenu()
    action = AYOptionalAction("Load", use_option=True, parent=menu)
    menu.addAction(action)
    qtbot.addWidget(menu)

    triggered = []
    optioned = []
    action.triggered.connect(lambda: triggered.append(True))
    action.option_clicked.connect(lambda: optioned.append(True))

    menu.popup(QtCore.QPoint(100, 100))
    qtbot.waitExposed(menu)
    widget = action.widget
    qtbot.mouseClick(
        widget,
        QtCore.Qt.MouseButton.LeftButton,
        pos=QtCore.QPoint(4, widget.height() // 2),
    )

    menu.popup(QtCore.QPoint(100, 100))
    qtbot.waitExposed(menu)
    widget = action.widget
    qtbot.mouseClick(
        widget,
        QtCore.Qt.MouseButton.LeftButton,
        pos=widget._option_rect().center(),
    )

    assert triggered == [True]
    assert optioned == [True]


def test_optional_menu_updates_explicit_hover_state(qtbot) -> None:
    menu = AYOptionalMenu()
    action = AYOptionalAction("Load", use_option=True, parent=menu)
    menu.addAction(action)
    qtbot.addWidget(menu)

    menu.popup(QtCore.QPoint(100, 100))
    qtbot.waitExposed(menu)
    menu.hovered.emit(action)

    assert action.widget._hovered is True


def test_optional_menu_uses_ayon_style(qtbot) -> None:
    menu = AYOptionalMenu()
    qtbot.addWidget(menu)

    # AYMenu forces AYONStyle so rows are measured and painted by the
    # same style, regardless of the application style.
    assert menu.style() is get_ayon_style()
    assert "paintEvent" not in AYOptionalMenu.__dict__
    assert AYOptionalMenu.paintEvent is AYMenu.paintEvent


def test_menu_is_frameless_popup(qtbot) -> None:
    # Windows keeps the corners outside of the rounded menu transparent
    #   only for frameless windows, they are black otherwise.
    menu = AYMenu()
    qtbot.addWidget(menu)

    flags = menu.windowFlags()
    assert flags & QtCore.Qt.WindowType.FramelessWindowHint
    assert flags & QtCore.Qt.WindowType.NoDropShadowWindowHint
    assert menu.windowType() == QtCore.Qt.WindowType.Popup
    assert menu.testAttribute(QtCore.Qt.WA_TranslucentBackground)


def test_menu_rows_fit_ayon_painting_with_parent_stylesheet(qtbot) -> None:
    # A stylesheet on the parent makes Qt measure the rows with the
    # stylesheet's 'QMenu::item' rules instead of the AYON style.
    parent = QtWidgets.QWidget()
    qtbot.addWidget(parent)
    parent.setStyleSheet("QMenu::item { padding: 6px 25px 6px 10px; }")

    menu = AYMenu(parent)
    submenu = AYMenu("Set frame range (with handles)", parent=menu)
    submenu.addAction("Sub-action")
    submenu_action = menu.addMenu(submenu)
    assert menu.style() is not get_ayon_style()

    opt = QtWidgets.QStyleOptionMenuItem()
    menu.initStyleOption(opt, submenu_action)
    painted_size = get_ayon_style().sizeFromContents(
        QtWidgets.QStyle.ContentsType.CT_MenuItem,
        opt,
        QtCore.QSize(0, 0),
        menu,
    )

    # Without enough width the label is painted into the submenu arrow
    row_width = menu.actionGeometry(submenu_action).width()
    assert row_width >= painted_size.width()


def test_menu_rows_measure_rich_text_labels(qtbot) -> None:
    # Labels may use the Qt rich text subset, the row must be sized by
    # the rendered text and not by the markup.
    menu = AYMenu()
    qtbot.addWidget(menu)
    plain_action = menu.addAction("Load (exr)")
    rich_action = menu.addAction("<b>Load</b> <i>(exr)</i>")

    def row_width(action: QtWidgets.QAction) -> int:
        opt = QtWidgets.QStyleOptionMenuItem()
        menu.initStyleOption(opt, action)
        return get_ayon_style().sizeFromContents(
            QtWidgets.QStyle.ContentsType.CT_MenuItem,
            opt,
            QtCore.QSize(0, 0),
            menu,
        ).width()

    markup_width = menu.fontMetrics().horizontalAdvance("<b></b><i></i>")
    width_diff = row_width(rich_action) - row_width(plain_action)
    assert 0 <= width_diff < markup_width


def test_rich_text_rows_with_tools_stylesheet(qtbot) -> None:
    # Under the tools stylesheet Qt measures normal rows itself, by the
    # label text including its markup. Widget rows are measured by the
    # AYON style, so rich text rows are not sized by their markup.
    parent = QtWidgets.QWidget()
    qtbot.addWidget(parent)
    parent.setStyleSheet(load_stylesheet())

    def popup_row(label: str) -> QtCore.QRect:
        menu = AYOptionalMenu(parent)
        action = AYOptionalAction(label, use_option=False, parent=menu)
        menu.addAction(action)
        menu.popup(QtCore.QPoint(0, 0))
        qtbot.waitExposed(menu)
        geometry = menu.actionGeometry(action)
        menu.close()
        return geometry

    plain_row = popup_row("Load coloured text")
    rich_row = popup_row("Load <font color='#e5a50a'>coloured</font> text")

    assert rich_row.height() == plain_row.height()
    assert rich_row.width() == plain_row.width()
