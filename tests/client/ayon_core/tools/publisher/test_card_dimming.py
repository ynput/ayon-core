"""Inactive product cards dim their whole content."""

from __future__ import annotations

from types import SimpleNamespace

from qtpy import QtGui, QtWidgets

from ayon_core.style import get_objected_colors
from ayon_core.tools.publisher.widgets.card_view_widgets import (
    InstanceCardWidget,
)
from ayon_core.tools.publisher.widgets.widgets import PublishPixmapLabel


def _make_card(qtbot, is_active):
    instance = SimpleNamespace(
        id="instance",
        label="modelProxy",
        variant="Proxy",
        product_name="modelProxy",
        folder_path="/film/sh020",
        task_name="animation",
        is_active=is_active,
        is_mandatory=False,
        parent_flags=0,
    )
    parent = QtWidgets.QWidget()
    qtbot.addWidget(parent)
    card = InstanceCardWidget(
        instance, SimpleNamespace(is_valid=True), True, None, parent
    )
    # Keep the parent alive, 'qtbot' holds only a weak reference
    return parent, card


def test_inactive_card_dims_context(qtbot):
    disabled_color = get_objected_colors("font-disabled").get_qcolor().name()
    _parent, card = _make_card(qtbot, is_active=False)
    label = card._label_widget

    assert "sh020 - animation" in label.text()
    assert disabled_color in label.text()

    card.set_active(True)

    assert disabled_color not in label.text()


def test_disabled_pixmap_is_dimmed(qtbot):
    pixmap = QtGui.QPixmap(16, 16)
    pixmap.fill(QtGui.QColor("#ffffff"))
    parent = QtWidgets.QWidget()
    parent.setStyleSheet("background: #000000;")
    qtbot.addWidget(parent)
    label = PublishPixmapLabel(pixmap, parent)
    label.resize(label.minimumSizeHint())
    parent.show()
    qtbot.waitExposed(parent)

    def center_value():
        image = label.grab().toImage()
        return image.pixelColor(
            image.width() // 2, image.height() // 2
        ).value()

    enabled_value = center_value()
    label.setEnabled(False)

    assert center_value() < enabled_value / 2
