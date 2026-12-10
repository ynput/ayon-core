"""Tests of 'ayon_core.lib.transcoding' using real oiiotool.

Skipped when no oiiotool with '--parallel-frames' support is found in
'AYON_OIIO_PATHS', the local 'ayon_third_party' addon resources or 'PATH'.
"""
from __future__ import annotations

import glob
import os
import subprocess

import pytest

from ayon_core.lib import get_addons_resources_dir, vendor_bin_utils
from ayon_core.lib.transcoding import convert_input_paths_for_ffmpeg


def _supports_parallel_frames(path: str) -> bool:
    # oiiotool 2.x builds do not know '--parallel-frames'
    try:
        output = subprocess.run(
            [path, "--help"], capture_output=True, text=True
        ).stdout
    except OSError:
        return False
    return "parallel-frames" in output


def _find_oiiotool() -> str | None:
    paths = (os.getenv("AYON_OIIO_PATHS") or "").split(os.pathsep)
    pattern = os.path.join(
        get_addons_resources_dir("ayon_third_party"),
        "oiio_*", "**", "oiiotool*",
    )
    paths.extend(sorted({
        os.path.dirname(path) for path in glob.glob(pattern, recursive=True)
    }))
    # A bare tool name is looked up in 'PATH'
    paths.append("oiiotool")
    return vendor_bin_utils.find_tool_in_custom_paths(
        paths, "oiiotool", _supports_parallel_frames
    )


@pytest.fixture
def oiiotool(monkeypatch):
    path = _find_oiiotool()
    if not path:
        pytest.skip("oiiotool not available")
    monkeypatch.setenv("AYON_OIIO_PATHS", path)
    monkeypatch.setattr(vendor_bin_utils.CachedToolPaths, "_cached_paths", {})
    return path


@pytest.fixture
def tmp_path(tmp_path_factory):
    """Give every test its own directory.

    The `pytest-ayon` plugin replaces the built-in `tmp_path` fixture with a
    session-scoped one, which would share files between tests.
    """
    return tmp_path_factory.mktemp("test")


def _make_exr(oiiotool: str, path: str) -> None:
    subprocess.run(
        [
            oiiotool, "--pattern", "constant:color=0.5,0.2,0.1", "4x4", "3",
            "-d", "half", "-o", path,
        ],
        check=True,
    )


@pytest.mark.parametrize(
    "filenames",
    [
        # Unpadded frames, e.g. Houdini '$F'
        ["render.999.exr", "render.1000.exr"],
        ["render.0999.exr", "render.1000.exr"],
        ["render_1001.exr", "render_1002.exr"],
    ],
)
def test_convert_input_paths_for_ffmpeg_sequence(
    oiiotool, tmp_path, filenames
):
    """Sequence is converted with one oiiotool call, keeping file names."""
    src_dir = tmp_path / "src"
    dst_dir = tmp_path / "dst"
    src_dir.mkdir()
    dst_dir.mkdir()
    input_paths = []
    for filename in filenames:
        path = str(src_dir / filename)
        _make_exr(oiiotool, path)
        input_paths.append(path)

    convert_input_paths_for_ffmpeg(input_paths, str(dst_dir))

    assert sorted(os.listdir(dst_dir)) == sorted(filenames)
