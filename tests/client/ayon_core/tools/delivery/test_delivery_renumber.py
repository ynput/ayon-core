"""Tests for frame renumbering of the Delivery tool."""
from __future__ import annotations

import types

from ayon_core.tools.delivery.delivery import DeliveryOptionsDialog


def _destination_frames(filenames: list[str], frame_offset: int) -> list:
    dialog = types.SimpleNamespace(
        anatomy=types.SimpleNamespace(fill_root=lambda path: path),
        _set_frame_template_data=(
            DeliveryOptionsDialog._set_frame_template_data
        ),
    )
    repre = {
        "context": {"frame": "1"},
        "files": [{"path": f"/publish/{name}"} for name in filenames],
    }
    frames = []
    template_data = {}
    for _src_path, error in DeliveryOptionsDialog._iter_repre_files(
        dialog, repre, template_data, True, frame_offset
    ):
        assert error is None
        frames.append(template_data["frame"])
    return sorted(frames)


def test_renumber_unpadded_sequence_across_digit_boundary():
    """First frame of '9, 10, 11' is 9, not '10' by string order."""
    frames = _destination_frames(
        ["render.9.exr", "render.10.exr", "render.11.exr"], 1001
    )
    assert frames == [1001, 1002, 1003]


def test_renumber_padded_sequence():
    frames = _destination_frames(
        ["render.0998.exr", "render.0999.exr", "render.1000.exr"], 1001
    )
    assert frames == [1001, 1002, 1003]
