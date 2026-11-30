"""Launcher keeps validity of application executables on actions refresh."""
from __future__ import annotations

import pytest

from ayon_core.tools.launcher.control import BaseLauncherController

VALIDITY = {"maya/2026": True, "nuke/17-1": False}


class ApplicationsAddon:
    """Applications addon where only 'maya/2026' has executable."""
    def __init__(self):
        self.requests = 0
        self.validated = []

    def get_application_items(self, project_name, task_id=None, **kwargs):
        self.requests += 1
        return [
            {"full_name": app_name, "executables": {}}
            for app_name in VALIDITY
        ]

    def validate_app_items_executable_paths(self, app_items):
        names = [app_item["full_name"] for app_item in app_items]
        self.validated.extend(names)
        return {name: VALIDITY[name] for name in names}


@pytest.mark.unit
def test_actions_refresh_keeps_validated_applications(monkeypatch):
    addon = ApplicationsAddon()
    controller = BaseLauncherController()
    controller._addons_manager = {"applications": addon}
    monkeypatch.setattr(
        controller._actions_model, "_get_action_objects", lambda: {}
    )
    validity = controller.get_app_executables_validity("project", VALIDITY)
    assert validity == VALIDITY

    # Launcher window refreshes actions every 10 seconds
    controller.refresh_actions()
    validity = controller.get_app_executables_validity("project", VALIDITY)
    assert validity == VALIDITY
    assert addon.requests == 1
    assert sorted(addon.validated) == sorted(VALIDITY)
