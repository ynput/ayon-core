import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from ayon_core.tools.browser.sitesync_columns import ACTIVE_FILTER_KEY
from ayon_core.tools.browser.ui.browser_group_by import (
    GROUP_BY_PRODUCT_KEY,
    GROUP_BY_STATUS_KEY,
    GROUP_BY_TAGS_KEY,
    build_attribute_groups,
)
from ayon_core.tools.browser.view_defaults import BROWSER_VIEW_DEFAULTS
from ayon_core.ui.components.table_filter import FilterCriterion
from ayon_core.ui.components.table_model import BatchFetchRequest

from ayon_core.tools.browser.ui.browser_controller import (
    BrowserWidgetController,
    _GroupCounts,
)
from ayon_core.tools.browser.control import BrowserController


@pytest.fixture(autouse=True)
def _mock_sitesync_addon(monkeypatch):
    # The Site Sync column provider looks up the addon on creation.
    addon_manager = Mock()
    addon_manager.get.return_value = None
    monkeypatch.setattr(
        "ayon_core.tools.browser.sitesync_columns.get_addons_manager",
        lambda: addon_manager,
    )


@pytest.fixture(autouse=True)
def _mock_contains_operator(monkeypatch):
    # Match typed text with 'like', as servers older than 1.17.5 do.
    monkeypatch.setattr(
        "ayon_core.tools.browser.ui.browser_controller"
        ".server_supports_contains_operator",
        lambda: False,
    )


@pytest.fixture(autouse=True)
def _mock_version_statistics(monkeypatch):
    # Servers since 1.15.5 calculate the filtered group counts.
    monkeypatch.setattr(
        "ayon_core.tools.browser.ui.browser_controller"
        ".server_supports_version_statistics",
        lambda: True,
    )


def _make_request(
    parent_id: str | None,
    page: int,
    page_size: int = 25,
    sort_key: str | None = None,
    descending: bool = False,
) -> BatchFetchRequest:
    return BatchFetchRequest(
        page=page,
        page_size=page_size,
        sort_key=sort_key,
        descending=descending,
        parent_id=parent_id,
    )


def test_extension_filter_is_not_forwarded_to_graphql():
    controller = BrowserWidgetController(BrowserController())
    controller.set_filter_criteria([
        FilterCriterion(
            key=ACTIVE_FILTER_KEY,
            attribute_label="Active Site",
            values=["Available"],
        )
    ])

    assert controller._get_query_filters()["version_filter"] == ""


@pytest.mark.parametrize(
    ("value", "expected"),
    [("Yes", True), ("No", False), ("true", True), ("false", False)],
)
def test_has_reviewables_filter_is_forwarded_to_versions_query(
    value, expected,
):
    controller = BrowserWidgetController(BrowserController())
    controller.set_filter_criteria([
        FilterCriterion(
            key="hasReviewables",
            attribute_label="Has Reviewables",
            values=[value],
        )
    ])

    query_filters = controller._get_query_filters()

    assert query_filters["has_reviewables"] is expected
    assert query_filters["version_filter"] == ""


@pytest.mark.parametrize(
    ("attribute_name", "values", "use_substring", "expected"),
    [
        (
            "families", ["render", "review"], False,
            {
                "key": "attrib.families",
                "value": ["render", "review"],
                "operator": "includesany",
            },
        ),
        (
            "comment", ["final"], True,
            {"key": "attrib.comment", "value": "%final%", "operator": "like"},
        ),
        (
            "intent", ["wip"], False,
            {"key": "attrib.intent", "value": ["wip"], "operator": "in"},
        ),
    ],
)
def test_attribute_filter_operator_follows_attribute_type(
    attribute_name, values, use_substring, expected,
):
    controller = BrowserWidgetController(BrowserController())
    controller._attributes_by_scope = {
        "version": {
            "families": {"type": "list_of_strings"},
            "comment": {"type": "string"},
            "intent": {"type": "string"},
        },
    }
    controller.set_filter_criteria([
        FilterCriterion(
            key=f"attr:version:{attribute_name}",
            attribute_label=attribute_name,
            values=values,
            use_substring=use_substring,
        )
    ])

    version_filter = controller._get_query_filters()["version_filter"]

    assert json.loads(version_filter)["conditions"] == [expected]


def _conditions(encoded: str) -> list:
    return json.loads(encoded)["conditions"] if encoded else []


@pytest.mark.parametrize(
    ("key", "value", "filter_name", "expected"),
    [
        (
            "attr:version:comment", "noValue", "version_filter",
            {"operator": "or", "conditions": [
                {"key": "attrib.comment", "operator": "isnull"},
                {"key": "attrib.comment", "value": "", "operator": "eq"},
            ]},
        ),
        (
            "author", "hasValue", "version_filter",
            {"operator": "and", "conditions": [
                {"key": "author", "operator": "notnull"},
                {"key": "author", "value": "", "operator": "ne"},
            ]},
        ),
        (
            "tags", "noValue", "version_filter",
            {"key": "tags", "value": [], "operator": "eq"},
        ),
        (
            "taskTags", "hasValue", "task_filter",
            {"key": "tags", "value": [], "operator": "ne"},
        ),
        (
            "attr:version:families", "noValue", "version_filter",
            {"key": "attrib.families", "value": [], "operator": "eq"},
        ),
        (
            "attr:version:forReview", "false", "version_filter",
            {"key": "attrib.forReview", "value": False, "operator": "eq"},
        ),
        (
            "tags", ["noValue", "wip"], "version_filter",
            {"operator": "or", "conditions": [
                {"key": "tags", "value": [], "operator": "eq"},
                {"key": "tags", "value": ["wip"], "operator": "includesany"},
            ]},
        ),
        (
            "attr:version:comment", ["noValue", "fin"], "version_filter",
            {"operator": "or", "conditions": [
                {"operator": "or", "conditions": [
                    {"key": "attrib.comment", "operator": "isnull"},
                    {"key": "attrib.comment", "value": "", "operator": "eq"},
                ]},
                {
                    "key": "attrib.comment",
                    "value": "%fin%",
                    "operator": "like",
                },
            ]},
        ),
    ],
)
def test_empty_and_boolean_filters_build_server_conditions(
    key, value, filter_name, expected,
):
    controller = BrowserWidgetController(BrowserController())
    controller._attributes_by_scope = {
        "version": {
            "comment": {"type": "string"},
            "families": {"type": "list_of_strings"},
            "forReview": {"type": "boolean"},
        },
    }
    controller.set_filter_criteria([
        FilterCriterion(
            key=key,
            attribute_label=key,
            values=value if isinstance(value, list) else [value],
            # Typed text next to "No value" arrives as a substring match.
            use_substring=key == "attr:version:comment"
            and isinstance(value, list),
        )
    ])

    query_filters = controller._get_query_filters()

    assert _conditions(query_filters[filter_name]) == [expected]


def test_controller_uses_browser_view_defaults():
    controller = BrowserWidgetController(BrowserController())
    defaults = BROWSER_VIEW_DEFAULTS

    assert controller.group_by_key == defaults.group_by_key
    assert controller.tree_mode is False
    assert controller.hide_empty_groups is not defaults.show_empty_groups
    assert (
        controller.include_folder_children
        is defaults.include_children
    )
    assert controller.featured_version_order == list(
        defaults.featured_version_order
    )
    assert controller.latest_per_folder is defaults.latest_per_folder


def test_fetch_product_group_headers_fetches_all_pages_and_deduplicates(
    monkeypatch,
):
    controller = BrowserWidgetController(BrowserController())
    controller._current_project = "test_project"
    controller._selected_folder_ids = ["folder_A"]

    calls: list[str | None] = []

    def fake_get_products_page(
        project_name,
        folder_id,
        page_size,
        cursor=None,
        sort_by=None,
        descending=False,
        folder_ids=None,
        product_filter="",
        **kwargs,
    ):
        calls.append(cursor)
        if cursor is None:
            return (
                [
                    {
                        "node": {
                            "id": "prod_1",
                            "name": "Product 1",
                            "productType": "render",
                        }
                    },
                    {
                        "node": {
                            "id": "prod_2",
                            "name": "Product 2",
                            "productType": "plate",
                        }
                    },
                ],
                {"hasNextPage": True, "endCursor": "cursor_1"},
            )
        return (
            [
                {
                    "node": {
                        "id": "prod_2",
                        "name": "Product 2",
                        "productType": "plate",
                    }
                },
                {
                    "node": {
                        "id": "prod_3",
                        "name": "Product 3",
                        "productType": "render",
                    }
                },
            ],
            {"hasNextPage": False, "endCursor": "cursor_2"},
        )

    monkeypatch.setattr(
        controller, "_get_products_page", fake_get_products_page
    )

    rows = controller._fetch_product_group_headers({
        "prod_1": 2,
        "prod_2": 3,
        "prod_3": 1,
    })

    assert calls == [None, "cursor_1"]
    assert [row["id"] for row in rows] == [
        "grp:product:Product 1",
        "grp:product:Product 2",
        "grp:product:Product 3",
    ]
    assert [row["product/version"] for row in rows] == [
        "Product 1",
        "Product 2",
        "Product 3",
    ]
    assert [row["child_count"] for row in rows] == [2, 3, 1]


def test_fetch_product_group_headers_uses_featured_filter_types(
    monkeypatch,
):
    controller = BrowserWidgetController(BrowserController())
    controller._current_project = "test_project"
    controller._featured_version_order = ["latestDone", "latest", "hero"]
    orders: list[list[str] | None] = []

    def fake_get_products_page(*args, **kwargs):
        orders.append(kwargs["featured_version_order"])
        return [], {"hasNextPage": False, "endCursor": None}

    monkeypatch.setattr(
        controller, "_get_products_page", fake_get_products_page
    )

    controller._fetch_product_group_headers({})
    controller.set_filter_criteria([
        FilterCriterion("version", "Version", ["Hero"]),
    ])
    controller._fetch_product_group_headers({})

    # Without a featured type filter the customization order is used
    assert orders == [None, ["hero"]]


def test_hero_group_header_acts_on_hero_version():
    controller = BrowserWidgetController(BrowserController())
    controller._current_project = "test_project"
    group_option = controller._group_by_options["product"]

    def build(featured_version):
        return controller._build_group_header_row(
            group_option,
            value="prod_1",
            label="Product 1",
            product_type="render",
            featured_version=featured_version,
        )

    base = {"id": "v3", "name": "v003", "parents": ["shot", "Product 1"]}

    hero_row = build({
        **base, "featuredVersionType": "hero", "heroVersionId": "hero_id"
    })
    assert hero_row["_version_id"] == "v3"
    assert hero_row["_action_version_id"] == "hero_id"

    # A regular version flagged as hero source is not the hero itself
    latest_row = build({
        **base, "featuredVersionType": "latest", "heroVersionId": "hero_id"
    })
    assert "_action_version_id" not in latest_row


def test_fetch_versions_page_prepends_folders_and_tracks_cursors(
    monkeypatch,
):
    controller = BrowserWidgetController(BrowserController())
    controller._current_project = "test_project"
    controller._selected_folder_ids = ["A", "B"]
    controller._include_folder_children = False

    calls: list[tuple[str, str]] = []

    def fake_get_child_folder_rows(parent_id: str):
        return [{"id": f"folder:{parent_id}", "has_children": True}]

    def fake_get_versions_page(
        project_name,
        folder_id,
        page_size,
        cursor=None,
        sort_by=None,
        descending=False,
        version_ids=None,
        include_folder_children=True,
        folder_ids=None,
        product_ids=None,
        version_filter="",
        product_filter="",
        **kwargs,
    ):
        calls.append((folder_ids[0], cursor))
        return (
            [{"node": {"id": f"version:{folder_ids[0]}"}}],
            {
                "hasNextPage": True,
                "endCursor": f"cursor:{folder_ids[0]}",
                "hasPreviousPage": False,
                "startCursor": "",
            },
        )

    monkeypatch.setattr(
        controller, "_get_child_folder_rows", fake_get_child_folder_rows
    )
    monkeypatch.setattr(
        controller, "_get_versions_page", fake_get_versions_page
    )
    monkeypatch.setattr(
        controller,
        "_transform_version_edge",
        lambda edge: {"id": edge["node"]["id"]},
    )

    result = controller.fetch_versions_page_batch(
        [_make_request("A", 0), _make_request("B", 0)]
    )

    assert calls == [("A", ""), ("B", "")]
    assert result["A"] == [
        {"id": "folder:A", "has_children": True},
        {"id": "version:A"},
    ]
    assert result["B"] == [
        {"id": "folder:B", "has_children": True},
        {"id": "version:B"},
    ]
    assert controller._page_cursors == {
        (*controller._page_key("A", None, False), 1): "cursor:A",
        (*controller._page_key("B", None, False), 1): "cursor:B",
    }


def test_fetch_versions_page_batch_continuation_uses_each_parent_cursor(
    monkeypatch,
):
    controller = BrowserWidgetController(BrowserController())
    controller._current_project = "test_project"
    controller._selected_folder_ids = ["A", "B"]
    # Only "A" has a second page to fetch.
    page_key = controller._page_key("A", None, False)
    controller._page_cursors = {(*page_key, 1): "cursor:A"}

    calls: list[tuple[str, str]] = []

    def fake_get_versions_page(
        project_name,
        folder_id,
        page_size,
        cursor=None,
        sort_by=None,
        descending=False,
        version_ids=None,
        include_folder_children=True,
        folder_ids=None,
        product_ids=None,
        version_filter="",
        product_filter="",
        **kwargs,
    ):
        calls.append((folder_ids[0], cursor))
        return (
            [{"node": {"id": f"version:{folder_ids[0]}:page1"}}],
            {
                "hasNextPage": False,
                "endCursor": f"cursor:{folder_ids[0]}:next",
                "hasPreviousPage": False,
                "startCursor": "",
            },
        )

    monkeypatch.setattr(
        controller, "_get_versions_page", fake_get_versions_page
    )
    monkeypatch.setattr(
        controller,
        "_transform_version_edge",
        lambda edge: {"id": edge["node"]["id"]},
    )

    result = controller.fetch_versions_page_batch(
        [_make_request("A", 1), _make_request("B", 1)]
    )

    assert calls == [("A", "cursor:A")]
    assert result["A"] == [{"id": "version:A:page1"}]
    assert result["B"] == []
    assert (*page_key, 2) not in controller._page_cursors


def test_group_counts_use_filtered_distribution(monkeypatch):
    controller = BrowserWidgetController(BrowserController())
    controller._current_project = "test_project"
    controller._selected_folder_ids = ["folder_A"]
    connection = Mock()
    connection.query_graphql.return_value = SimpleNamespace(
        errors=None,
        data={
            "data": {
                "project": {
                    "versions": {
                        "fieldStats": [{
                            "columnName": "tags",
                            "valueFilledCount": 3,
                            "valueNotFilledCount": 0,
                            "distribution": [
                                {
                                    "value": ["Animation", "Review"],
                                    "count": 2,
                                },
                                {
                                    "value": ["Animation"],
                                    "count": 1,
                                },
                            ],
                        }]
                    }
                }
            }
        },
    )
    monkeypatch.setattr(
        "ayon_core.tools.browser.ui.browser_controller."
        "ayon_api.get_server_api_connection",
        lambda: connection,
    )

    counts = controller._get_group_counts(
        controller._group_by_options[GROUP_BY_TAGS_KEY]
    )

    assert counts == _GroupCounts(
        counts={"Animation": 3, "Review": 2},
        total=3,
        ungrouped=0,
    )
    variables = connection.query_graphql.call_args.args[1]
    assert variables["folderIds"] == ["folder_A"]
    assert variables["targets"] == [{
        "field": "tags",
        "aggregations": ["DISTRIBUTION", "FILLED", "NOT_FILLED"],
    }]


def test_product_group_counts_normalize_uuid_values(monkeypatch):
    controller = BrowserWidgetController(BrowserController())
    controller._current_project = "test_project"
    controller._selected_folder_ids = ["folder_A"]
    connection = Mock()
    connection.query_graphql.return_value = SimpleNamespace(
        errors=None,
        data={
            "data": {
                "project": {
                    "versions": {
                        "fieldStats": [{
                            "columnName": "product_id",
                            "valueFilledCount": 1,
                            "valueNotFilledCount": 0,
                            "distribution": [{
                                "value": (
                                    "6c035657-168d-11f1-aa74-60cf848a5b16"
                                ),
                                "count": 1,
                            }],
                        }]
                    }
                }
            }
        },
    )
    monkeypatch.setattr(
        "ayon_core.tools.browser.ui.browser_controller."
        "ayon_api.get_server_api_connection",
        lambda: connection,
    )

    counts = controller._get_group_counts(
        controller._group_by_options[GROUP_BY_PRODUCT_KEY]
    )

    assert counts.counts == {
        "6c035657168d11f1aa7460cf848a5b16": 1,
    }


def test_group_counts_control_empty_status_rows(monkeypatch):
    controller = BrowserWidgetController(BrowserController())
    controller._current_project = "test_project"
    controller._selected_folder_ids = ["folder_A"]
    controller._group_by_key = GROUP_BY_STATUS_KEY
    controller._project_info = {
        "by_name": {
            "statuses": {
                "Done": {"icon": "check", "color": "#00ff00"},
                "Blocked": {"icon": "block", "color": "#ff0000"},
            }
        }
    }
    monkeypatch.setattr(
        controller,
        "_get_group_counts",
        lambda _group: _GroupCounts({"Done": 4}, total=4),
    )
    monkeypatch.setattr(
        controller,
        "_get_group_inventory_counts",
        lambda _group: {"Done": 10, "Blocked": 5},
    )

    controller._hide_empty_groups = True
    rows = controller._fetch_group_headers()

    assert [row["product/version"] for row in rows] == ["Done"]
    assert rows[0]["child_count"] == 4
    assert rows[0]["has_children"] is True

    controller._hide_empty_groups = False
    rows = controller._fetch_group_headers()
    rows_by_name = {row["product/version"]: row for row in rows}

    assert set(rows_by_name) == {"Done", "Blocked"}
    assert rows_by_name["Blocked"]["child_count"] == 0
    assert rows_by_name["Blocked"]["has_children"] is False


def test_missing_filtered_counts_keep_product_groups_expandable(monkeypatch):
    controller = BrowserWidgetController(BrowserController())
    controller._current_project = "test_project"
    controller._selected_folder_ids = ["folder_A"]
    controller._group_by_key = GROUP_BY_PRODUCT_KEY
    monkeypatch.setattr(
        controller,
        "_get_group_counts",
        lambda _group: None,
    )
    monkeypatch.setattr(
        controller,
        "_get_group_inventory_counts",
        lambda _group: {},
    )
    monkeypatch.setattr(
        controller,
        "_fetch_product_group_headers",
        lambda counts, *_args: [{
            "counts": counts,
            "has_children": counts is None,
        }],
    )

    rows = controller._fetch_group_headers()

    assert rows == [{"counts": None, "has_children": True}]


def test_missing_filtered_counts_fall_back_to_group_inventory(monkeypatch):
    controller = BrowserWidgetController(BrowserController())
    controller._current_project = "test_project"
    controller._group_by_key = GROUP_BY_STATUS_KEY
    controller._hide_empty_groups = True
    controller._project_info = {
        "by_name": {
            "statuses": {
                "Done": {"icon": "check", "color": "#00ff00"},
                "Blocked": {"icon": "block", "color": "#ff0000"},
            }
        }
    }
    monkeypatch.setattr(
        controller,
        "_get_group_counts",
        lambda _group: None,
    )
    monkeypatch.setattr(
        controller,
        "_get_group_inventory_counts",
        lambda _group: {"Done": 3, "Blocked": 0},
    )

    rows = controller._fetch_group_headers()

    assert [row["product/version"] for row in rows] == ["Done"]
    assert rows[0]["child_count"] == 3
    assert rows[0]["has_children"] is True


def test_attribute_grouping_only_exposes_scalar_types():
    options = build_attribute_groups({
        "approved": {"type": "boolean"},
        "priority": {"type": "integer"},
        "department": {"type": "string"},
        "reviewers": {"type": "list_of_strings"},
        "metadata": {"type": "dict"},
    })

    assert [option.attribute_name for option in options] == [
        "approved",
        "priority",
        "department",
    ]


def test_boolean_attribute_group_uses_scalar_equality():
    controller = BrowserWidgetController(BrowserController())
    controller._attributes_by_scope = {
        "version": {"approved": {"type": "boolean"}},
    }

    version_filter, product_filter = controller._build_version_filter(
        "attr:approved",
        "true",
    )

    assert product_filter == ""
    assert version_filter == (
        '{"conditions": [{"key": "attrib.approved", '
        '"value": true, "operator": "eq"}]}'
    )
