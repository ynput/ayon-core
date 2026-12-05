"""Tests for 'prepare_representations' of farm publish."""
from __future__ import annotations

from unittest import mock

from ayon_core.pipeline.farm.pyblish_functions import prepare_representations


def _anatomy():
    anatomy = mock.Mock()
    anatomy.find_root_template_from_path.side_effect = (
        lambda path: (True, path)
    )
    return anatomy


def test_prepare_representations_slate_with_two_sequences():
    """Slate frame is prepended once, not once per collected sequence.

    E.g. Nuke stereo ('%V') render with slate gives two sequences.
    """
    exp_files = [
        f"/renders/{view}/render_{view}.{frame}.exr"
        for view in ("left", "right")
        for frame in range(1000, 1004)
    ]
    skeleton = {
        "frameStartHandle": 1001,
        "frameEndHandle": 1003,
        "useSequenceForReview": False,
        "slate": True,
        "families": ["render"],
        "colorspace": None,
        "fps": 25,
    }
    with mock.patch.dict("os.environ", {"AYON_HOST_NAME": "nuke"}):
        representations = prepare_representations(
            skeleton,
            exp_files,
            _anatomy(),
            aov_filter={},
            skip_integration_repre_list=[],
            do_not_add_review=True,
            context=None,
            color_managed_plugin=mock.Mock(),
        )

    assert len(representations) == 2
    for repre in representations:
        assert repre["frameStart"] == 1000, repre
        assert len(repre["files"]) == 4, repre
