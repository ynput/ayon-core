"""Burnin values that change per frame are drawn on their own frame."""
from __future__ import annotations

import importlib.util
import os
import sys
import types

import pytest

import ayon_core.lib


@pytest.fixture
def otio_burnin(monkeypatch):
    """Load a private copy of 'otio_burnin' without ffmpeg and the adapter.

    The copy is not added to 'sys.modules', so patching it does not leak
    into other tests.
    """
    try:
        import otio_burnins_adapter  # noqa: F401
    except ImportError:
        ffmpeg_burnins = types.ModuleType("ffmpeg_burnins")
        ffmpeg_burnins.Burnins = object
        for name in (
            "TOP_LEFT", "TOP_CENTERED", "TOP_RIGHT",
            "BOTTOM_LEFT", "BOTTOM_CENTERED", "BOTTOM_RIGHT",
        ):
            setattr(ffmpeg_burnins, name, name.lower())
        adapter = types.ModuleType("otio_burnins_adapter")
        adapter.ffmpeg_burnins = ffmpeg_burnins
        monkeypatch.setitem(sys.modules, "otio_burnins_adapter", adapter)
        monkeypatch.setitem(
            sys.modules, "otio_burnins_adapter.ffmpeg_burnins", ffmpeg_burnins
        )

    monkeypatch.setattr(
        ayon_core.lib, "get_ffmpeg_tool_args", lambda *args: ["ffmpeg"]
    )
    spec = importlib.util.find_spec("ayon_core.scripts.otio_burnin")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("input_rate, options_fps, video_start", [
    # Default 'fps' of the adapter's TimeCodeOptions on a 25 fps input
    (25.0, 24, 0.0),
    # Rounded NTSC rate from the instance on a 24000/1001 input
    (24000 / 1001, 23.976, 0.0),
    # Video starts 0.58 frame after another stream of the container
    (24.0, 24, 0.024),
])
def test_per_frame_text_switches_on_its_frame(
    otio_burnin, input_rate, options_fps, video_start
):
    """Each listed value is shown on its own frame of the input."""
    frame_count = 120

    class _Burnins(otio_burnin.ModifiedBurnins):
        frame_rate = input_rate
        _video_stream = {"start_time": str(video_start)}

        def __init__(self):
            self.ffprobe_data = {"format": {"start_time": "0.000000"}}
            self.filters = {"drawtext": []}
            self.cleanup_paths = []

        def add_text(self, *args, **kwargs):
            pass

    burnin = _Burnins()
    burnin.add_per_frame_text(
        "{focalLength}",
        "top_left",
        1001,
        1000 + frame_count,
        {"{focalLength}": {
            "values": list(range(frame_count)),
            "keys": ["focalLength"],
        }},
        options={"fps": options_fps},
    )
    (path,) = burnin.cleanup_paths
    with open(path, "r") as stream:
        lines = stream.read().splitlines()
    os.remove(path)

    commands = []
    for line in lines:
        seconds, _, command = line.partition(" ")
        commands.append((float(seconds), command))

    for frame in range(frame_count):
        frame_time = video_start + frame / input_rate
        # Exact timestamps and milliseconds like in mkv
        for timestamp in (frame_time, round(frame_time, 3)):
            shown = [
                command
                for seconds, command in commands
                if seconds <= timestamp
            ][-1]
            assert shown.endswith(f"text='{frame}';"), (frame, timestamp)
