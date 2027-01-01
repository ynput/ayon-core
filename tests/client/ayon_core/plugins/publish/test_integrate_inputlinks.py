"""Tests for linking published versions to their input versions."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Iterable

import pyblish.api
import pytest

from ayon_core.plugins.publish import integrate_inputlinks
from ayon_core.plugins.publish.integrate_inputlinks import (
    IntegrateInputLinksAYON,
)

Link = tuple[str, str, str]


class _Server:
    """Server with links as link type, input id and output id."""

    page_size = 300

    def __init__(self) -> None:
        self.links: list[Link] = []
        self.created: list[Link] = []
        self.queries = 0
        self.paged_version_ids: set[str] = set()

    def query_graphql(
        self, _query: str, variables: dict[str, Any]
    ) -> SimpleNamespace:
        self.queries += 1
        edges = []
        for version_id in variables["versionIds"]:
            links = self._get_input_links(version_id, variables["linkTypes"])
            edges.append({"node": {
                "id": version_id,
                "links": {
                    "pageInfo": {"hasNextPage": len(links) > self.page_size},
                    "edges": links[:self.page_size],
                },
            }})
        # The server returns no more versions than asked for
        edges = edges[:variables["versionsCount"]]
        return SimpleNamespace(
            errors=None,
            data={"data": {"project": {"versions": {"edges": edges}}}},
        )

    def get_versions_links(
        self,
        _project_name: str,
        version_ids: Iterable[str],
        link_types: Iterable[str],
        link_direction: str,
    ) -> dict[str, list[dict[str, str]]]:
        assert link_direction == "in"
        self.paged_version_ids.update(version_ids)
        return {
            version_id: self._get_input_links(version_id, link_types)
            for version_id in version_ids
        }

    def create_links_bulk(self, _project_name: str, links) -> None:
        self.created = [
            (link.link_type, link.input_id, link.output_id) for link in links
        ]
        self.links.extend(self.created)

    def _get_input_links(
        self, version_id: str, link_types: Iterable[str]
    ) -> list[dict[str, str]]:
        return [
            {"linkType": link_type, "entityId": input_id}
            for link_type, input_id, output_id in self.links
            if output_id == version_id and link_type in link_types
        ]


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> _Server:
    server = _Server()
    monkeypatch.setattr(integrate_inputlinks, "ayon_api", SimpleNamespace(
        get_server_version_tuple=lambda: (1, 15, 8),
        get_versions_links=server.get_versions_links,
        make_sure_link_type_exists=lambda *_: None,
        query_graphql=server.query_graphql,
    ))
    monkeypatch.setattr(
        integrate_inputlinks, "create_links_bulk", server.create_links_bulk
    )
    return server


def _publish(
    loaded: list[str], inputs_by_version_id: dict[str, list[str]]
) -> None:
    context = pyblish.api.Context()
    context.data.update(projectName="project", loadedVersions=loaded)
    context.create_instance(
        "workfile",
        productBaseType="workfile",
        versionEntity={"id": "workfile"},
    )
    for version_id, input_versions in inputs_by_version_id.items():
        context.create_instance(
            version_id,
            productBaseType="model",
            versionEntity={"id": version_id},
            inputVersions=input_versions,
        )
    IntegrateInputLinksAYON().process(context)


def test_existing_links_use_single_query(server: _Server):
    _publish(["a", "b", "c"], {"model1": ["a", "a", "b"], "model2": ["b"]})

    assert server.queries == 1
    assert not server.paged_version_ids
    assert sorted(server.created) == [
        ("generative", "a", "model1"),
        ("generative", "b", "model1"),
        ("generative", "b", "model2"),
        ("generative", "workfile", "model1"),
        ("generative", "workfile", "model2"),
        ("reference", "a", "workfile"),
        ("reference", "b", "workfile"),
        ("reference", "c", "workfile"),
    ]


def test_existing_links_are_not_created_again(server: _Server):
    server.links = [
        ("generative", "a", "model1"),
        # Same versions, but not the type of link that is published
        ("reference", "workfile", "model1"),
        ("generative", "a", "workfile"),
    ]
    _publish(["a"], {"model1": ["a", "b"]})

    assert sorted(server.created) == [
        ("generative", "b", "model1"),
        ("generative", "workfile", "model1"),
        ("reference", "a", "workfile"),
    ]

    _publish(["a"], {"model1": ["a", "b"]})
    assert server.created == []


def test_version_with_more_links_than_a_page(server: _Server):
    loaded = [f"input{idx}" for idx in range(server.page_size + 1)]
    _publish(loaded, {"model1": ["a"]})
    _publish([*loaded, "new"], {"model1": ["a"]})

    assert server.paged_version_ids == {"workfile"}
    assert server.created == [("reference", "new", "workfile")]
