"""Timecodes next to burnin values that change per frame."""
from __future__ import annotations

import importlib.util
import sys
import types

import pytest

import ayon_core.lib


def _frames_to_timecode(frames, framerate):
    """Same as 'ffmpeg_burnins._frames_to_timecode' of the adapter."""
    return "{:02d}:{:02d}:{:02d}:{:02d}".format(
        int(frames / (3600 * framerate)),
        int(frames / (60 * framerate) % 60),
        int(frames / framerate % 60),
        int(frames % framerate))


class _FakeBurnins:
    TOP_LEFT = "top_left"

    def __init__(self, source, ffprobe_data, options, first_frame):
        self.ffprobe_data = {"streams": [{
            "codec_type": "video",
            "width": 960,
            "height": 540,
            "r_frame_rate": "25/1",
            "tags": {"timecode": "01:00:00:00"},
        }]}
        self._streams = self.ffprobe_data["streams"]
        self.frame_rate = 25.0
        self.per_frame_texts = []

    def add_per_frame_text(
        self, text, align, frame_start, frame_end, listed_keys
    ):
        self.per_frame_texts.append((text, listed_keys))

    def render(self, *args, **kwargs):
        pass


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
        ffmpeg_burnins._frames_to_timecode = _frames_to_timecode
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


def _per_frame_values(otio_burnin, data, template):
    burnins = []

    class _Burnins(_FakeBurnins):
        def __init__(self, *args):
            super().__init__(*args)
            burnins.append(self)

    otio_burnin.ModifiedBurnins = _Burnins
    otio_burnin.burnins_from_data(
        "input.mp4", "output.mp4", data,
        codec_data=["-y"],
        burnin_values={"TOP_LEFT": template},
    )
    ((text, listed_keys),) = burnins[0].per_frame_texts
    return text, {
        key: item["values"] for key, item in listed_keys.items()
    }


def test_timecodes_next_to_listed_value(otio_burnin):
    """Timecodes count up per frame next to a value listed per frame."""
    text, values = _per_frame_values(
        otio_burnin,
        {
            "frame_start": 1001,
            "frame_end": 1003,
            "frame_start_tc": 1001,
            "focalLength": [35, 40, 50],
        },
        "{focalLength}mm {timecode} {source_timecode}",
    )
    assert text == "{focalLength}mm {timecode} {source_timecode}"
    assert values == {
        "{focalLength}": [35, 40, 50],
        "{timecode}": ["00:00:40:01", "00:00:40:02", "00:00:40:03"],
        "{source_timecode}": ["01:00:00:00", "01:00:00:01", "01:00:00:02"],
    }


def test_source_timecode_follows_rendered_frames(otio_burnin):
    """Source timecode follows the frame numbers of a review with gaps."""
    _, values = _per_frame_values(
        otio_burnin,
        {
            "frame_start": 1001,
            "frame_end": 1005,
            "frame_start_tc": 1001,
            "current_frame": [1001, 1003, 1005],
        },
        "{current_frame} {source_timecode}",
    )
    assert values == {
        "{current_frame}": ["1001", "1003", "1005"],
        "{source_timecode}": ["01:00:00:00", "01:00:00:02", "01:00:00:04"],
    }


def test_timecodes_count_over_frame_range(otio_burnin):
    """Timecodes keep counting when the listed value is shorter."""
    _, values = _per_frame_values(
        otio_burnin,
        {
            "frame_start": 1001,
            "frame_end": 1004,
            "frame_start_tc": 1001,
            "focalLength": [35, 40],
        },
        "{focalLength}mm {source_timecode}",
    )
    assert values["{source_timecode}"] == [
        "01:00:00:00", "01:00:00:01", "01:00:00:02", "01:00:00:03"
    ]
