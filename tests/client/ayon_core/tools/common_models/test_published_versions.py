"""Tests for versions published from workfiles."""

from __future__ import annotations

import pytest

from ayon_core.tools.common_models import (
    ProductTypeIconMapping,
    UserItem,
    published_versions,
)

WORKFILE_V001 = "{root[work]}/demo/sh010/work/layout/sh010_layout_v001.ma"
WORKFILE_V002 = "{root[work]}/demo/sh010/work/layout/sh010_layout_v002.ma"
WORKFILE_V003 = "{root[work]}/demo/sh010/work/layout/sh010_layout_v003.ma"
CREATED_AT = "2026-12-04T11:37:06.218232+00:00"


class _ProjectsModel:
    def get_project_entity(self, project_name):
        return {"statuses": [{
            "name": "Pending review",
            "color": "#ffcd19",
            "icon": "visibility",
            "shortName": "PRV",
            "state": "in_progress",
        }]}

    def get_product_type_icons_mapping(self, project_name):
        return ProductTypeIconMapping(
            {"icon": "deployed_code", "color": "#cccccc"},
            [{"name": "render", "icon": "photo_library", "color": "#a3c"}],
        )


class _UsersModel:
    def get_user_items_by_name(self, project_name):
        return {"roy": UserItem("roy", "Roy Nieterau", None, None, True)}


def _model() -> published_versions.PublishedVersionsModel:
    return published_versions.PublishedVersionsModel(
        _ProjectsModel(), _UsersModel()
    )


def _version(
    version_id: str,
    path: str,
    source: str,
    product_type: str = "model",
    status: str = "Pending review",
    author: str = "roy",
) -> dict:
    return {
        "id": version_id,
        "version": int(path.rsplit("/v", 1)[-1]),
        "path": path,
        "author": author,
        "status": status,
        "createdAt": CREATED_AT,
        "attrib": {"source": source},
        "product": {
            "productType": product_type,
            "productBaseType": product_type,
        },
    }


def test_versions_are_found_by_source_in_one_query(monkeypatch):
    calls = []

    def get_versions(project_name, **kwargs):
        calls.append((project_name, kwargs))
        yield _version("1", "/shots/sh010/modelMain/v002", WORKFILE_V001)
        yield _version("2", "/shots/sh010/modelMain/v001", WORKFILE_V001)
        # Published to another folder than the workfile is in
        yield _version("3", "/assets/char/hero/rigMain/v004", WORKFILE_V001)
        yield _version("4", "/shots/sh010/workfileLayout/v002", WORKFILE_V002)

    monkeypatch.setattr(
        published_versions.ayon_api, "get_versions", get_versions
    )

    result = _model().get_version_items(
        "demo", "sh010", [WORKFILE_V001, WORKFILE_V002, WORKFILE_V003]
    )

    assert len(calls) == 1
    project_name, kwargs = calls[0]
    assert project_name == "demo"
    assert kwargs["hero"] is False
    [condition] = kwargs["filters"]["conditions"]
    assert condition["key"] == "attrib.source"
    assert condition["operator"] == "in"
    assert sorted(condition["value"]) == [
        WORKFILE_V001, WORKFILE_V002, WORKFILE_V003
    ]

    assert [
        (item.version_id, item.folder_path, item.product_name, item.version)
        for item in result[WORKFILE_V001]
    ] == [
        ("3", "/assets/char/hero", "rigMain", 4),
        ("2", "/shots/sh010", "modelMain", 1),
        ("1", "/shots/sh010", "modelMain", 2),
    ]
    assert [item.version_id for item in result[WORKFILE_V002]] == ["4"]
    # Workfile without published versions
    assert WORKFILE_V003 not in result


def test_versions_have_project_status_product_icon_and_author(monkeypatch):
    def get_versions(project_name, **kwargs):
        yield _version(
            "1", "/shots/sh010/renderMain/v001", WORKFILE_V001, "render"
        )
        # Not defined on the project
        yield _version(
            "2", "/shots/sh010/rigMain/v001", WORKFILE_V001, "rig",
            status="Removed status", author="former_artist",
        )

    monkeypatch.setattr(
        published_versions.ayon_api, "get_versions", get_versions
    )

    render, rig = _model().get_version_items(
        "demo", "sh010", [WORKFILE_V001]
    )[WORKFILE_V001]

    assert render.product_icon["name"] == "photo_library"
    assert render.status == "Pending review"
    assert render.status_color == "#ffcd19"
    assert render.status_icon == "visibility"
    assert render.author == "roy"
    assert render.author_full_name == "Roy Nieterau"
    assert render.created_at == CREATED_AT

    assert rig.product_icon["name"] == "deployed_code"
    assert rig.status == "Removed status"
    assert rig.status_color is None
    assert rig.status_icon is None
    assert rig.author == "former_artist"
    assert rig.author_full_name is None

    assert published_versions.PublishedVersionItem.from_data(
        render.to_data()
    ) == render


def test_versions_are_cached_per_folder(monkeypatch):
    queried_paths = []

    def get_versions(project_name, filters, **kwargs):
        paths = filters["conditions"][0]["value"]
        queried_paths.append(sorted(paths))
        if WORKFILE_V001 in paths:
            yield _version("1", "/shots/sh010/modelMain/v001", WORKFILE_V001)

    monkeypatch.setattr(
        published_versions.ayon_api, "get_versions", get_versions
    )
    model = _model()

    result = model.get_version_items(
        "demo", "sh010", [WORKFILE_V001, WORKFILE_V002]
    )
    assert list(result) == [WORKFILE_V001]
    assert queried_paths == [[WORKFILE_V001, WORKFILE_V002]]

    # Cached, also the workfile without published versions
    result = model.get_version_items(
        "demo", "sh010", [WORKFILE_V001, WORKFILE_V002]
    )
    assert list(result) == [WORKFILE_V001]
    assert len(queried_paths) == 1

    # Only workfile that is not cached yet is queried
    model.get_version_items(
        "demo", "sh010", [WORKFILE_V002, WORKFILE_V003]
    )
    assert queried_paths[1:] == [[WORKFILE_V003]]

    # Other folder has own cache
    model.get_version_items("demo", "sh020", [WORKFILE_V001])
    assert queried_paths[2:] == [[WORKFILE_V001]]

    model.reset()
    result = model.get_version_items("demo", "sh010", [WORKFILE_V001])
    assert list(result) == [WORKFILE_V001]
    assert queried_paths[3:] == [[WORKFILE_V001]]


def test_no_query_without_workfiles(monkeypatch):
    def get_versions(*args, **kwargs):
        pytest.fail("Versions should not be queried")

    monkeypatch.setattr(
        published_versions.ayon_api, "get_versions", get_versions
    )

    assert _model().get_version_items("demo", "sh010", []) == {}
