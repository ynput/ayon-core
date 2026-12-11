"""Tests for the IntegrateAsset plugin."""
from __future__ import annotations

import copy
import logging
import uuid
from unittest import mock

import pyblish.api
import pytest
from ayon_api.operations import OperationsSession
from ayon_api.utils import create_entity_id

from ayon_core.lib import StringTemplate
from ayon_core.pipeline.publish import PublishError
from ayon_core.plugins.publish.integrate import IntegrateAsset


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


def _repre(name: str = "hda") -> dict:
    return {"name": name, "ext": "hda", "files": f"{name}.hda"}


def _existing_repre(name: str) -> dict:
    return {
        "id": create_entity_id(),
        "name": name,
        "attrib": {},
        "data": {},
        "files": [],
    }


def _integrate(
    repres: list[dict],
    existing_repres: list[dict],
    repre_ids: dict[str, str] | None = None,
    append: bool = False,
) -> tuple[dict[str, str], list[tuple[str, str]]]:
    """Integrate representations of one instance without a server.

    Returns:
        Representation id by name and the (type, entity id) of operations
            sent to the server, in order.

    """
    anatomy = mock.Mock(roots={})
    anatomy.get_template_item.return_value = {
        "path": StringTemplate("{representation}.{ext}")
    }
    context = pyblish.api.Context()
    context.data["projectName"] = "test_project"
    context.data["anatomy"] = anatomy
    context.data["ayonAttributes"] = {"representation": {}}
    instance = context.create_instance("test")
    instance.data["anatomyData"] = {"user": {"name": "test_user"}}
    instance.data["stagingDir"] = "staging"
    instance.data["publishDir"] = "publish"
    instance.data["versionEntity"] = {"id": create_entity_id(), "version": 1}
    instance.data["append"] = append
    if repre_ids is not None:
        instance.data["representationIds"] = repre_ids
    existing_repres_by_name = {
        existing["name"].lower(): existing
        for existing in existing_repres
    }

    con = mock.Mock()
    plugin = IntegrateAsset()
    with mock.patch.object(
        IntegrateAsset, "get_template_name", return_value="publish"
    ), mock.patch.object(IntegrateAsset, "get_files_info", return_value=[]):
        prepared_instance = plugin._prepare_instance(
            instance,
            repres,
            mock.Mock(),
            existing_repres_by_name,
            OperationsSession(con=con),
        )
        plugin._prepare_representation_operations(
            context, [prepared_instance]
        )
    prepared_instance.operations.commit()
    con.send_batch_operations.assert_called_once()
    project_name, server_operations = (
        con.send_batch_operations.call_args.args
    )
    assert project_name == "test_project"
    ids_by_name = {
        prepared.representation["name"]: prepared.representation["id"]
        for prepared in prepared_instance.prepared_representations
    }
    return ids_by_name, [
        (operation["type"], operation["entityId"])
        for operation in server_operations
    ]


def test_existing_representation_id_is_reused() -> None:
    """Without an assigned id the same-name representation is updated."""
    existing = _existing_repre("hda")
    ids_by_name, operations = _integrate([_repre()], [existing])
    assert ids_by_name == {"hda": existing["id"]}
    assert operations == [("update", existing["id"])]


def test_assigned_representation_id_is_used() -> None:
    """An id assigned on the instance is used for the new entity."""
    repre_id = create_entity_id()
    ids_by_name, operations = _integrate(
        [_repre()], [], repre_ids={"hda": repre_id}
    )
    assert ids_by_name == {"hda": repre_id}
    assert operations == [("create", repre_id)]


def test_assigned_representation_id_matches_name_case_insensitive() -> None:
    """Names match case-insensitively, like existing representations."""
    repre_id = create_entity_id()
    ids_by_name, _ = _integrate(
        [_repre("hda")], [], repre_ids={"HDA": repre_id}
    )
    assert ids_by_name == {"hda": repre_id}


def test_assigned_representation_id_not_copied_with_representation() -> None:
    """A renamed copy of a representation does not get its assigned id."""
    repre = _repre("hda")
    review = copy.deepcopy(repre)
    review["name"] = "review"
    repre_id = create_entity_id()
    ids_by_name, operations = _integrate(
        [repre, review], [], repre_ids={"hda": repre_id}
    )
    assert ids_by_name["hda"] == repre_id
    assert ids_by_name["review"] != repre_id
    assert operations == [
        ("create", repre_id),
        ("create", ids_by_name["review"]),
    ]


def test_assigned_representation_id_without_representation_warns(
    caplog,
) -> None:
    """An assigned id for a name with no representation is not used."""
    with caplog.at_level(logging.WARNING):
        ids_by_name, _ = _integrate(
            [_repre("hda")], [], repre_ids={"usd": create_entity_id()}
        )
    assert "'usd'" in caplog.text
    assert len(ids_by_name) == 1


def test_assigned_representation_id_matches_existing() -> None:
    """An assigned id equal to the existing one updates that entity."""
    existing = _existing_repre("hda")
    ids_by_name, operations = _integrate(
        [_repre()], [existing], repre_ids={"hda": existing["id"]}
    )
    assert ids_by_name == {"hda": existing["id"]}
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
    ids_by_name, operations = _integrate(
        [_repre()],
        [replaced, other],
        repre_ids={"hda": repre_id},
        append=append,
    )
    assert ids_by_name == {"hda": repre_id}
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
        _integrate([_repre()], [], repre_ids={"hda": repre_id})
