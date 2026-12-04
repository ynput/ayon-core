"""Tests for the publisher progress bar styling inside host applications."""

from __future__ import annotations

from qtpy import QtWidgets

from ayon_core.style import load_stylesheet

# Substance 3D Painter sets this on its QApplication.
HOST_STYLESHEET = "QProgressBar::chunk { width: 20px; }"


def test_host_chunk_width_does_not_split_gradient(qtbot):
    """The gradient spans the whole fill, not one 20 px chunk at a time."""
    app = QtWidgets.QApplication.instance()
    app.setStyleSheet(HOST_STYLESHEET)
    try:
        window = QtWidgets.QWidget()
        qtbot.addWidget(window)
        window.setStyleSheet(load_stylesheet())
        progress_bar = QtWidgets.QProgressBar(window)
        progress_bar.setObjectName("PublishProgressBar")
        progress_bar.setTextVisible(False)
        progress_bar.setValue(100)
        progress_bar.resize(202, 20)
        image = progress_bar.grab().toImage()
    finally:
        app.setStyleSheet("")

    # Same offset inside the 1st and 10th 20 px chunk: equal when split.
    dpr = image.devicePixelRatio()
    y = image.height() // 2
    start = image.pixelColor(int(5 * dpr), y)
    end = image.pixelColor(int(185 * dpr), y)
    assert end.green() - start.green() > 10
