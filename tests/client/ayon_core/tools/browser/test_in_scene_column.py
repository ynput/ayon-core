from __future__ import annotations

import threading
from dataclasses import replace
from unittest.mock import Mock, patch

import pytest

from ayon_core.host import ILoadHost
from ayon_core.tools.browser.columns import (
    BrowserColumnContext,
    BrowserColumnManager,
)
from ayon_core.tools.browser.in_scene_column import (
    IN_SCENE_KEY,
    InSceneColumnProvider,
    _LoadedIds,
)
from ayon_core.tools.browser.ui._browser_model import (
    VisibilityAwarePaginatedTableModel,
)
from ayon_core.ui.components.table_model import TableColumn

REPRE_ID = "00000000-0000-0000-0000-000000000001"
OTHER_REPRE_ID = "00000000-0000-0000-0000-000000000002"


def _context(project_name: str = "test") -> BrowserColumnContext:
    return BrowserColumnContext(
        project_name=project_name,
        category="hierarchy",
        selected_folder_ids=("folder",),
        selected_task_ids=(),
        enabled_column_keys=frozenset({IN_SCENE_KEY}),
        active_filters=(),
        group_by_key="none",
        include_folder_children=False,
    )


def _rows() -> list[dict]:
    return [
        {"id": "v1", "entityType": "Version"},
        {"id": "v2", "entityType": "Version"},
    ]


class _Host:
    """Host that records the threads its scene is read on."""

    def __init__(self, containers: list[dict]) -> None:
        self.containers = containers
        self.read_threads: list[threading.Thread] = []
        self.mock = Mock(spec=ILoadHost)
        self.mock.get_containers.side_effect = self._get_containers

    def _get_containers(self):
        self.read_threads.append(threading.current_thread())
        # Hosts return generators that read the scene while iterated
        yield from self.containers


@pytest.fixture
def resolve():
    """Resolve representation ids to versions without a server."""
    with patch(
        "ayon_core.tools.browser.in_scene_column"
        ".server_supports_representation_filter",
        return_value=True,
    ), patch.object(
        InSceneColumnProvider,
        "_resolve_via_representation_filter",
        return_value=_LoadedIds(
            version_ids=frozenset({"v1"}),
            product_ids=frozenset({"p1"}),
        ),
    ) as resolve_mock:
        yield resolve_mock


def test_enrich_rows_does_not_read_the_scene(resolve):
    host = _Host([{"representation": REPRE_ID}])
    provider = InSceneColumnProvider(host=host.mock)
    context = _context()

    provider.prepare(context)
    rows = _rows()
    worker = threading.Thread(
        target=provider.enrich_rows, args=(context, rows)
    )
    worker.start()
    worker.join()

    assert host.read_threads == [threading.main_thread()]
    assert [row[IN_SCENE_KEY] for row in rows] == ["Yes", "No"]
    resolve.assert_called_once_with("test", {REPRE_ID})


def test_prepare_reuses_scene_until_load_finishes(resolve):
    host = _Host([{"representation": REPRE_ID}])
    loader_controller = Mock()
    provider = InSceneColumnProvider(
        host=host.mock, loader_controller=loader_controller
    )
    context = _context()

    provider.prepare(context)
    provider.prepare(context)
    provider.enrich_rows(context, _rows())
    provider.enrich_rows(context, _rows())
    assert len(host.read_threads) == 1
    assert resolve.call_count == 1

    topic, callback = loader_controller.register_event_callback.call_args[0]
    assert topic == "load.finished"
    host.containers.append({"representation": OTHER_REPRE_ID})
    callback({"error_info": []})
    provider.prepare(context)
    provider.enrich_rows(context, _rows())

    assert len(host.read_threads) == 2
    resolve.assert_called_with("test", {REPRE_ID, OTHER_REPRE_ID})


def test_prepare_skips_containers_of_other_projects(resolve):
    host = _Host([
        {"representation": REPRE_ID, "project_name": "other"},
        {"representation": OTHER_REPRE_ID},
        {"representation": "not-an-id"},
    ])
    provider = InSceneColumnProvider(host=host.mock)
    context = _context()

    provider.prepare(context)
    provider.enrich_rows(context, _rows())

    resolve.assert_called_once_with("test", {OTHER_REPRE_ID})


def test_prepare_survives_scene_changing_during_listing(resolve):
    def _get_containers():
        yield {"representation": REPRE_ID}
        raise ValueError("No object matches name: model_CON")

    host = Mock(spec=ILoadHost)
    host.get_containers.side_effect = _get_containers
    provider = InSceneColumnProvider(host=host)
    context = _context()

    provider.prepare(context)
    rows = _rows()
    provider.enrich_rows(context, rows)

    assert [row[IN_SCENE_KEY] for row in rows] == ["No", "No"]
    resolve.assert_not_called()


def test_manager_prepares_only_requested_providers():
    host = _Host([{"representation": REPRE_ID}])
    manager = BrowserColumnManager([InSceneColumnProvider(host=host.mock)])

    manager.prepare(replace(_context(), enabled_column_keys=frozenset()))
    assert host.read_threads == []

    manager.prepare(_context())
    assert host.read_threads == [threading.main_thread()]


def test_page_fetch_reads_scene_on_main_thread(qtbot, resolve):
    host = _Host([{"representation": REPRE_ID}])
    manager = BrowserColumnManager([InSceneColumnProvider(host=host.mock)])
    context = _context()
    fetch_threads: list[threading.Thread] = []

    def _fetch_page(_page, _page_size, _sort_key, _descending, _parent_id):
        fetch_threads.append(threading.current_thread())
        return manager.enrich_rows(context, _rows())

    model = VisibilityAwarePaginatedTableModel(
        fetch_page=_fetch_page,
        prepare_fetch=lambda: manager.prepare(context),
        columns=[TableColumn(IN_SCENE_KEY, "In scene")],
    )
    model.set_fetch_enabled(True)
    with qtbot.waitSignal(model.page_fetched, timeout=5000):
        model.reset_data()

    assert fetch_threads
    assert threading.main_thread() not in fetch_threads
    assert host.read_threads == [threading.main_thread()]
    assert {
        row["id"]: row[IN_SCENE_KEY] for row in model.get_loaded_rows()
    } == {"v1": "Yes", "v2": "No"}
