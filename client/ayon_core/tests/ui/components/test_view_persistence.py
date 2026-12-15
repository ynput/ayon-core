"""Round-trip tests for saving and resetting Views.

These cover the paths where a captured :class:`ViewSettings` has to
survive its way to the manager and back: a view row taken straight from
the listing endpoint, the "reset to AYON defaults" action, and the
working view a project switch starts from.
"""

import uuid
from unittest.mock import Mock

import pytest

from ayon_core.ui.components.views.data_models import (
    ColumnState,
    GroupingDef,
    Scope,
    View,
    ViewSettings,
)
from ayon_core.ui.components.views.view_bindings import ViewBindings
from ayon_core.ui.components.views.view_manager import (
    DEFAULT_VIEW_LABEL,
    ViewManager,
)
from ayon_core.ui.components.views.view_selector import AYViewSelector


VIEW_TYPE = "versions"


def _defaults() -> ViewSettings:
    """Return consumer defaults with every tracked slice populated."""
    return ViewSettings(
        columns=[ColumnState(name="a", visible=True)],
        sort_by="a",
        sort_desc=False,
        row_height=34,
        grouping=GroupingDef(group_by=None, show_empty_groups=False),
        extra={"myTasksFilter": False, "displayType": "table"},
    )


class _FakeTableView:
    """Minimal stand-in for :class:`AYTableView`'s bindings surface."""

    def __init__(self) -> None:
        self._row_height: int | None = None
        self.column_state: list[ColumnState] = []

    def set_row_height(self, height: int) -> None:
        self._row_height = height

    def row_height(self) -> int | None:
        return self._row_height

    def get_column_state(self) -> list[ColumnState]:
        return list(self.column_state)

    def set_column_state(self, states: list[ColumnState]) -> None:
        self.column_state = list(states)


def _make_bindings(table_view=None) -> ViewBindings:
    model = Mock()
    model.capture_settings.return_value = ViewSettings()
    return ViewBindings(
        model=model,
        table_view=table_view,
        default_settings=_defaults,
    )


# ---------------------------------------------------------------------------
# Row height
# ---------------------------------------------------------------------------

def test_capture_reports_the_live_row_height():
    table_view = _FakeTableView()
    bindings = _make_bindings(table_view)
    bindings.apply(ViewSettings(row_height=24))

    assert table_view.row_height() == 24
    assert bindings.capture().row_height == 24


def test_capture_falls_back_to_defaults_instead_of_zero():
    # No table view to measure: a captured 0 would be stored as
    # "unset" and silently reset to the defaults on the next apply.
    bindings = _make_bindings()

    assert bindings.capture().row_height == _defaults().row_height


def test_row_height_survives_a_payload_round_trip():
    settings = ViewSettings(row_height=24)
    restored = ViewSettings.from_payload(settings.to_payload())

    assert restored.row_height == 24


# ---------------------------------------------------------------------------
# Saving a view listed by the manager
# ---------------------------------------------------------------------------

class _LazyManager:
    """Manager that lists views without their settings, as the server does."""

    def __init__(self, stored: View) -> None:
        self._stored = stored
        self.saved: View | None = None

    def list_views(self, view_type: str) -> list[View]:
        summary = View(
            id=self._stored.id,
            label=self._stored.label,
            view_type=self._stored.view_type,
        )
        summary.loaded = False
        return [summary]

    def load_view(self, view: View) -> View:
        if view.loaded or not view.id:
            return view
        return View.from_payload(self._stored.to_payload())

    def save_view(self, view: View) -> View:
        # Mirrors ServerViewManager.save_view: a view that still claims
        # its settings are unfetched gets them filled in from storage.
        if not view.loaded and view.id:
            stored = self.load_view(view)
            if stored is not view:
                view.settings = stored.settings
                view.loaded = True
        self.saved = view
        return view


def test_saving_a_listed_view_keeps_the_captured_settings():
    stored = View(
        id="v1",
        label="Small rows",
        view_type=VIEW_TYPE,
        settings=ViewSettings(row_height=34),
    )
    manager = _LazyManager(stored)
    table_view = _FakeTableView()
    table_view.set_row_height(24)
    bindings = _make_bindings(table_view)

    listed = manager.list_views(VIEW_TYPE)[0]
    assert listed.loaded is False

    AYViewSelector._capture_into(
        Mock(_bindings=bindings), listed
    )
    manager.save_view(listed)

    assert manager.saved is not None
    assert manager.saved.settings.row_height == 24


# ---------------------------------------------------------------------------
# Reset to the AYON defaults
# ---------------------------------------------------------------------------

@pytest.fixture
def reset_selector():
    """A selector stub exercising only :meth:`apply_default_settings`."""
    table_view = _FakeTableView()
    bindings = _make_bindings(table_view)
    selector = Mock(spec=AYViewSelector)
    selector._bindings = bindings
    selector._manager = Mock()
    selector._manager.get_working_view.return_value = View(
        id="w1", label="Working", view_type=VIEW_TYPE, working=True
    )
    selector._view_type = VIEW_TYPE
    selector._current_user = "me"
    selector._applying_view = False
    selector._working_view_timer = Mock()
    selector.apply_default_settings = (
        lambda: AYViewSelector.apply_default_settings(selector)
    )
    return selector, bindings, table_view


def test_reset_applies_every_default_slice(reset_selector):
    selector, bindings, table_view = reset_selector
    # Diverge from the defaults on every tracked slice first.
    bindings.apply(
        ViewSettings(
            columns=[ColumnState(name="b", visible=True)],
            sort_by="b",
            sort_desc=True,
            row_height=24,
            grouping=GroupingDef(group_by="product"),
            extra={"myTasksFilter": True, "displayType": "grid"},
        )
    )

    selector.apply_default_settings()

    applied = selector.view_applied.emit.call_args.args[0]
    assert applied.settings.grouping.group_by is None
    assert applied.settings.row_height == 34
    assert applied.settings.extra["myTasksFilter"] is False
    assert applied.settings.extra["displayType"] == "table"
    assert table_view.row_height() == 34
    assert bindings._last_grouping.group_by is None


def test_reset_persists_the_working_view(reset_selector):
    selector, _bindings, _table_view = reset_selector

    selector.apply_default_settings()

    # The working view is saved, so the reset survives a restart.
    selector._update_working_view.assert_called_once_with()
    # ...and the reset is not left looking like an unsaved edit.
    selector._clear_modified.assert_called_once_with()


def test_reset_targets_the_working_view(reset_selector):
    selector, _bindings, _table_view = reset_selector

    selector.apply_default_settings()

    assert selector._current_view.working is True
    assert selector._current_view.loaded is True


# ---------------------------------------------------------------------------
# Switching projects
# ---------------------------------------------------------------------------

class _ProjectViewManager(ViewManager):
    """Keeps studio views and each project's views apart, as the server."""

    def __init__(self, project_name: str, views: dict[str, list[View]]):
        super().__init__()
        self.project_name = project_name
        # "" holds the studio views, every other key one project's views.
        self._views = views

    def set_project(self, project_name: str) -> None:
        self.project_name = project_name
        self.project_changed.emit(project_name)

    def _bucket(self, scope: Scope) -> list[View]:
        key = "" if scope == Scope.STUDIO else self.project_name
        return self._views.setdefault(key, [])

    def list_views(self, view_type: str) -> list[View]:
        views = self._bucket(Scope.STUDIO) + self._bucket(Scope.PROJECT)
        return [v for v in views if v.view_type == view_type]

    def save_view(self, view: View) -> View:
        view.id = view.id or uuid.uuid4().hex
        bucket = self._bucket(view.scope)
        bucket[:] = [v for v in bucket if v.id != view.id] + [view]
        return view

    def delete_view(self, view_id: str) -> None:
        for bucket in self._views.values():
            bucket[:] = [v for v in bucket if v.id != view_id]


def _default_view(scope: Scope, row_height: int) -> View:
    return View(
        id=f"base-{scope.value}",
        label=DEFAULT_VIEW_LABEL,
        scope=scope,
        view_type=VIEW_TYPE,
        settings=ViewSettings(row_height=row_height),
    )


def _switching_selector(qtbot, views: dict[str, list[View]]):
    """Open a selector in project "a", where the user has a working view."""
    views.setdefault("a", []).append(
        View(
            id="working-a",
            label="Working",
            working=True,
            view_type=VIEW_TYPE,
            settings=ViewSettings(row_height=20),
        )
    )
    manager = _ProjectViewManager("a", views)
    table_view = _FakeTableView()
    table_view.column_state_changed = Mock()
    table_view.header = Mock()
    filter_bar = Mock()
    filter_bar.get_criteria.return_value = []
    model = Mock()
    model.capture_settings.side_effect = ViewSettings
    bindings = ViewBindings(
        model=model,
        table_view=table_view,
        filter_bar=filter_bar,
        default_settings=_defaults,
    )
    selector = AYViewSelector(
        bindings=bindings, manager=manager, view_type=VIEW_TYPE
    )
    qtbot.addWidget(selector)
    assert table_view.row_height() == 20
    return manager, table_view


@pytest.mark.parametrize(
    "project, expected_row_height",
    [
        ("b", 50),  # no project default: the studio default applies
        ("c", 60),  # the project default wins over the studio default
    ],
)
def test_switching_project_starts_from_its_default_view(
    qtbot, project, expected_row_height
):
    manager, table_view = _switching_selector(
        qtbot,
        {
            "": [_default_view(Scope.STUDIO, 50)],
            "c": [_default_view(Scope.PROJECT, 60)],
        },
    )

    manager.set_project(project)

    assert table_view.row_height() == expected_row_height
    working = manager.get_working_view(VIEW_TYPE)
    assert working.settings.row_height == expected_row_height


def test_switching_project_without_defaults_uses_builtin_defaults(qtbot):
    manager, table_view = _switching_selector(qtbot, {})

    manager.set_project("b")

    assert table_view.row_height() == _defaults().row_height
    working = manager.get_working_view(VIEW_TYPE)
    assert working.settings.row_height == _defaults().row_height


def test_switching_back_restores_the_project_working_view(qtbot):
    manager, table_view = _switching_selector(
        qtbot, {"": [_default_view(Scope.STUDIO, 50)]}
    )

    manager.set_project("b")
    manager.set_project("a")

    assert table_view.row_height() == 20
