"""Publish status bar states, busy icon and first launch overlay."""

from __future__ import annotations

from unittest import mock

import pytest
from qtpy import QtCore, QtWidgets

from ayon_core.pipeline.publish.report import LogsSummary
from ayon_core.style import get_objected_colors
from ayon_core.tools.publisher.widgets.publish_frame import PublishFrame
from ayon_core.ui.style_types import get_ayon_style
from ayon_core.tools.publisher.window import _LoadingOverlay


class FakeController:
    def register_event_callback(self, topic, callback):
        pass


def _wait_for_fade(qtbot, frame):
    qtbot.waitUntil(
        lambda: (
            frame._color_anim.state() == QtCore.QAbstractAnimation.Stopped
        ),
        timeout=2000,
    )


def test_status_colors_fade_from_shown_colors(qtbot):
    frame = PublishFrame(FakeController(), 4, None)
    qtbot.addWidget(frame)
    frame.show()
    frame._set_success_property()
    idle_colors = frame._colors

    frame._set_success_property(3)

    # Starts from the colors shown now instead of jumping
    assert frame._colors == idle_colors
    _wait_for_fade(qtbot, frame)
    progress_colors = frame._colors
    assert progress_colors[0] != idle_colors[0]

    frame._set_success_property(4)

    assert frame._colors == progress_colors
    _wait_for_fade(qtbot, frame)
    assert frame._colors == idle_colors


def test_in_progress_icon_spins_until_state_changes(qtbot):
    frame = PublishFrame(FakeController(), 4, None)
    qtbot.addWidget(frame)
    frame.show()
    label = frame._main_label

    frame._set_success_property(3)
    first_key = label.pixmap().cacheKey()

    qtbot.waitUntil(
        lambda: label.pixmap().cacheKey() != first_key, timeout=1000
    )

    frame._set_success_property(0)
    assert frame._busy_anim.state() == QtCore.QAbstractAnimation.Stopped


def test_loading_overlay_covers_parent_and_fades_out(qtbot):
    parent = QtWidgets.QWidget()
    qtbot.addWidget(parent)
    overlay = _LoadingOverlay(parent)
    parent.resize(300, 200)
    parent.show()
    qtbot.waitExposed(parent)

    assert overlay.geometry() == parent.rect()
    assert overlay.isVisible()

    overlay.fade_out()

    qtbot.waitUntil(overlay.isHidden, timeout=2000)


class StoppedController(FakeController):
    """Publishing stopped after validation passed."""

    def __init__(self, warned_instance_ids=()):
        self._logs_summary = LogsSummary(
            warned_instance_ids=set(warned_instance_ids),
            errored_instance_ids=set(),
            errored_plugin_ids=set(),
            warned_plugin_ids=set(),
        )

    def get_publish_report(self):
        report = mock.Mock()
        report.get_logs_summary.return_value = self._logs_summary
        return report

    def get_publish_progress(self):
        return 5

    def publish_can_continue(self):
        return True

    def publish_has_validated(self):
        return True

    def publish_has_crashed(self):
        return False

    def publish_has_validation_errors(self):
        return False

    def publish_has_finished(self):
        return False


@pytest.mark.parametrize(
    ("stop_after_validation", "label", "icon_name"),
    [
        (True, "Validation passed", "check_circle"),
        # Paused by user after validation passed
        (False, "Publish paused", "pause_circle"),
    ],
)
def test_stopped_state_after_validation(
    qtbot, stop_after_validation, label, icon_name
):
    frame = PublishFrame(StoppedController(), 4, None)
    qtbot.addWidget(frame)

    frame._on_publish_start({"stop_after_validation": stop_after_validation})
    frame._on_publish_stop()

    assert frame._main_text == label
    assert frame._state_icon[0] == icon_name


@pytest.mark.parametrize(
    ("warned_instance_ids", "color_name"),
    [
        ((), "tertiary"),
        # Context plugins log without instance id
        ((None,), "warning"),
    ],
)
def test_validation_passed_icon_color_by_warnings(
    qtbot, warned_instance_ids, color_name
):
    frame = PublishFrame(StoppedController(warned_instance_ids), 4, None)
    qtbot.addWidget(frame)

    frame._on_publish_start({"stop_after_validation": True})
    frame._on_publish_stop()

    colors = {
        "tertiary": get_ayon_style().model.palette()[
            "--md-sys-color-tertiary-dark"
        ],
        "warning": get_objected_colors(
            "publisher", "warning"
        ).get_qcolor().name(),
    }
    assert frame._main_text == "Validation passed"
    assert frame._state_icon == ("check_circle", colors[color_name])
