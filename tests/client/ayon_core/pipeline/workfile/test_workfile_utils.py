"""Tests for workfile utils."""
from __future__ import annotations

from unittest.mock import patch

from ayon_core.pipeline.workfile import utils as workfile_utils


@patch("ayon_core.pipeline.Anatomy")
@patch.object(
    workfile_utils.ayon_api, "get_workfiles_info", lambda *a, **kw: []
)
def test_get_workfiles_info_without_anatomy(anatomy_cls):
    """'anatomy' is optional, the function creates it when not passed."""
    result = workfile_utils.get_workfiles_info(
        "/projects/test/work/sh010_comp_v001.ma", "test", "task-id"
    )
    assert result is None
    anatomy_cls.assert_called_once_with("test")
