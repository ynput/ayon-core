"""Update dialog can be postponed and stays hidden until the reminder."""
from __future__ import annotations

from unittest import mock

import pytest

pytest.importorskip("aiohttp_middlewares")

from ayon_core.tools.tray.ui import tray as tray_module  # noqa: E402
from ayon_core.tools.tray.ui.dialogs import UpdateDialog  # noqa: E402


@pytest.fixture
def dialog(qapp):
    dialog = UpdateDialog(5)
    postponed = []
    restarted = []
    dialog.postpone_requested.connect(postponed.append)
    dialog.restart_requested.connect(lambda: restarted.append(True))
    dialog.show()
    yield dialog, postponed, restarted
    dialog.hide()


def _remind_in_minutes(dialog, minutes):
    for action in dialog._remind_menu.actions():
        if action.data() == minutes:
            action.trigger()
            return
    raise AssertionError(f"No 'Remind me later' option for {minutes} min")


def _remind_in_hours(dialog, hours):
    _remind_in_minutes(dialog, hours * 60)


@pytest.mark.parametrize(
    "action, expected",
    [
        (lambda d: _remind_in_minutes(d, 5), [5]),
        (lambda d: _remind_in_hours(d, 1), [60]),
        (lambda d: _remind_in_hours(d, 2), [2 * 60]),
        (lambda d: _remind_in_hours(d, 8), [8 * 60]),
        (lambda d: _remind_in_hours(d, 24), [24 * 60]),
        (lambda d: d.reject(), [5]),
        (lambda d: d.close(), [5]),
        (lambda d: d.close_silently(), []),
    ],
    ids=[
        "5min", "1h", "2h", "8h", "24h",
        "escape", "close", "close_silently",
    ],
)
def test_dialog_postpone(dialog, action, expected):
    dialog, postponed, restarted = dialog
    action(dialog)
    assert not dialog.isVisible()
    assert postponed == expected
    assert restarted == []


def test_dialog_restart(dialog):
    dialog, postponed, restarted = dialog
    dialog._restart_btn.click()
    assert not dialog.isVisible()
    assert restarted == [True]
    assert postponed == []


def _menu_minutes(dialog):
    return [
        None if action.isSeparator() else action.data()
        for action in dialog._remind_menu.actions()
    ]


def test_remind_menu_starts_with_check_interval(qapp):
    dialog = UpdateDialog(5)
    assert _menu_minutes(dialog) == [5, None, 60, 2 * 60, 8 * 60, 24 * 60]


def test_remind_menu_without_duplicate_interval(qapp):
    dialog = UpdateDialog(2 * 60)
    assert _menu_minutes(dialog) == [2 * 60, None, 60, 8 * 60, 24 * 60]


def test_dialog_without_update_checks(qapp):
    dialog = UpdateDialog(0)
    assert _menu_minutes(dialog) == [60, 2 * 60, 8 * 60, 24 * 60]


@pytest.fixture
def bundles(monkeypatch):
    bundles = {"productionBundle": "Bundle_B"}
    monkeypatch.setenv("AYON_BUNDLE_NAME", "Bundle_A")
    monkeypatch.setattr(tray_module, "is_dev_mode_enabled", lambda: False)
    monkeypatch.setattr(tray_module, "is_staging_enabled", lambda: False)
    monkeypatch.setattr(
        tray_module.ayon_api, "get_bundles", lambda: dict(bundles)
    )
    return bundles


@pytest.fixture
def manager(qapp, monkeypatch, bundles):
    monkeypatch.setattr(
        tray_module,
        "get_studio_settings",
        lambda: {"core": {"update_check_interval": 5}},
    )
    for name in (
        "WSEventsModel",
        "TrayAddonsManager",
        "HostListener",
        "ConsoleInterpreterWindow",
        "PublishReportViewerWindow",
        "set_tray_server_url",
    ):
        monkeypatch.setattr(tray_module, name, mock.MagicMock())

    manager = tray_module.TrayManager(mock.MagicMock(), None)
    manager._restart_action = mock.MagicMock()
    yield manager
    manager._update_remind_timer.stop()
    if manager._outdated_dialog is not None:
        manager._outdated_dialog.hide()


def test_postponed_dialog_stays_hidden(manager):
    manager._validate_bundle()
    dialog = manager._outdated_dialog
    assert dialog.isVisible()

    _remind_in_minutes(dialog, 5)
    assert manager._update_remind_timer.isActive()
    assert manager._update_remind_timer.interval() == 5 * 60 * 1000

    # Update check, bundle event or reconnect during the reminder time
    manager._validate_bundle()
    assert not dialog.isVisible()
    manager._restart_action.setVisible.assert_called_with(True)


def test_dialog_shows_when_reminder_is_due(manager, qtbot):
    manager._validate_bundle()
    dialog = manager._outdated_dialog
    _remind_in_hours(dialog, 24)
    assert manager._update_remind_timer.interval() == 24 * 60 * 60 * 1000

    manager._update_remind_timer.start(1)
    qtbot.waitUntil(dialog.isVisible)


@pytest.mark.parametrize(
    "postpone",
    [
        lambda d: _remind_in_minutes(d, 5),
        lambda d: _remind_in_hours(d, 8),
    ],
    ids=["5min", "8h"],
)
def test_new_bundle_waits_for_reminder(manager, bundles, qtbot, postpone):
    manager._validate_bundle()
    dialog = manager._outdated_dialog
    postpone(dialog)

    bundles["productionBundle"] = "Bundle_C"
    manager._validate_bundle()
    assert not dialog.isVisible()
    assert manager._update_remind_timer.isActive()

    manager._update_remind_timer.start(1)
    qtbot.waitUntil(dialog.isVisible)


def test_current_bundle_closes_dialog(manager, bundles):
    manager._validate_bundle()
    dialog = manager._outdated_dialog
    assert dialog.isVisible()

    bundles["productionBundle"] = "Bundle_A"
    manager._validate_bundle()
    assert not dialog.isVisible()
    assert not manager._update_remind_timer.isActive()
    manager._restart_action.setVisible.assert_called_with(False)
