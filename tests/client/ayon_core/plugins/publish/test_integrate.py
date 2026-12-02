"""Tests for the IntegrateAsset plugin."""
from __future__ import annotations

import uuid
from unittest import mock

import pyblish.api
import pytest
from ayon_api.operations import OperationsSession
from ayon_api.utils import create_entity_id

from ayon_core.lib import StringTemplate
from ayon_core.pipeline.publish import PublishError
from ayon_core.plugins.publish.integrate import (
    IntegrateAsset,
    _PreparedInstance,
)


def _create_instance(representations) -> pyblish.api.Instance:
    context = pyblish.api.Context()
    instance = context.create_instance("test")
    instance.data["representations"] = representations
    return instance


@pytest.mark.parametrize("representations", [None, []])
def test_filter_representations_empty(representations) -> None:
    """Missing or empty representations return an empty list."""
    instance = _create_instance(representations)
    assert IntegrateAsset().filter_representations(instance) == []


def test_filter_representations_skips_delete_tag() -> None:
    """Representations tagged 'delete' are filtered out."""
    keep = {"name": "abc", "tags": []}
    instance = _create_instance([keep, {"name": "mov", "tags": ["delete"]}])
    assert IntegrateAsset().filter_representations(instance) == [keep]


@pytest.mark.parametrize(
    "representations",
    [{"name": "abc"}, "abc"],
)
def test_filter_representations_invalid_type(representations) -> None:
    """Non list representations raise a TypeError."""
    instance = _create_instance(representations)
    with pytest.raises(TypeError):
        IntegrateAsset().filter_representations(instance)


def _repre(name: str = "hda", **kwargs) -> dict:
    return {"name": name, "ext": "hda", "files": f"{name}.hda", **kwargs}


def _existing_repre(name: str) -> dict:
    return {
        "id": create_entity_id(),
        "name": name,
        "attrib": {},
        "data": {},
        "files": [],
    }


def _integrate_representation(
    repre: dict,
    existing_repres: list[dict],
    append: bool = False,
) -> tuple[dict, list[tuple[str, str]]]:
    """Prepare a representation and return its entity and operations."""
    context = pyblish.api.Context()
    context.data["projectName"] = "test_project"
    context.data["anatomy"] = None
    context.data["ayonAttributes"] = {"representation": {}}
    instance = context.create_instance("test")
    instance.data["anatomyData"] = {"user": {"name": "test_user"}}
    instance.data["publishDir"] = "publish"
    instance.data["append"] = append
    existing_repres_by_name = {
        existing["name"].lower(): existing
        for existing in existing_repres
    }

    plugin = IntegrateAsset()
    prepared = plugin.prepare_representation(
        repre,
        {"path": StringTemplate("{representation}.{ext}")},
        existing_repres_by_name,
        {"id": create_entity_id(), "version": 1},
        "staging",
        instance,
    )
    con = mock.Mock()
    operations = OperationsSession(con=con)
    prepared_instance = _PreparedInstance(
        instance=instance,
        prepared_representations=[prepared],
        operations=operations,
        existing_repres_by_name=existing_repres_by_name,
        resource_destinations=set(),
        anatomy=None,
        preferred_root_name=None,
    )
    with mock.patch.object(IntegrateAsset, "get_files_info", return_value=[]):
        plugin._prepare_representation_operations(
            context, [prepared_instance]
        )
    operations.commit()
    con.send_batch_operations.assert_called_once()
    project_name, server_operations = (
        con.send_batch_operations.call_args.args
    )
    assert project_name == "test_project"
    return prepared.representation, [
        (operation["type"], operation["entityId"])
        for operation in server_operations
    ]


def test_existing_representation_id_is_reused() -> None:
    """Without an assigned id the same-name representation is updated."""
    existing = _existing_repre("hda")
    entity, operations = _integrate_representation(_repre(), [existing])
    assert entity["id"] == existing["id"]
    assert operations == [("update", existing["id"])]


def test_assigned_representation_id_is_used() -> None:
    """An id assigned by a publish plugin is used for the new entity."""
    repre_id = create_entity_id()
    entity, operations = _integrate_representation(_repre(id=repre_id), [])
    assert entity["id"] == repre_id
    assert operations == [("create", repre_id)]


def test_assigned_representation_id_matches_existing() -> None:
    """An assigned id equal to the existing one updates that entity."""
    existing = _existing_repre("hda")
    entity, operations = _integrate_representation(
        _repre(id=existing["id"]), [existing]
    )
    assert entity["id"] == existing["id"]
    assert operations == [("update", existing["id"])]


@pytest.mark.parametrize("append", [False, True])
def test_assigned_representation_id_replaces_existing(append) -> None:
    """A same-name representation with another id is replaced.

    The old entity is deleted before the new one is created, also when
    appending, because representation names are unique per version.
    """
    replaced = _existing_repre("hda")
    other = _existing_repre("abc")
    repre_id = create_entity_id()
    entity, operations = _integrate_representation(
        _repre(id=repre_id), [replaced, other], append=append
    )
    assert entity["id"] == repre_id
    expected = [("delete", replaced["id"])]
    if not append:
        expected.append(("delete", other["id"]))
    expected.append(("create", repre_id))
    assert operations == expected


@pytest.mark.parametrize(
    "repre_id",
    ["", "abc", 123, str(uuid.uuid4()), create_entity_id().upper()],
)
def test_invalid_assigned_representation_id(repre_id) -> None:
    """An assigned id that is not a valid entity id fails the publish."""
    with pytest.raises(PublishError):
        _integrate_representation(_repre(id=repre_id), [])
