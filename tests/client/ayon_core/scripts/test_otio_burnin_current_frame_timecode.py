"""Frame number and timecode in one burnin position are both drawn."""
from __future__ import annotations

import importlib.util
import math
import re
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
        ffmpeg_burnins.TimeCodeOptions = dict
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


def _burnin_filters(otio_burnin, monkeypatch, value, frame_start_tc):
    """Run 'burnins_from_data' and return its filters and measured texts."""
    size_texts = []

    def _get_drawtext_kwargs(align, resolution, text, options):
        size_texts.append(text)
        return {"x": 0, "y": 0}

    filters = []

    class _Burnins(otio_burnin.ModifiedBurnins):
        frame_rate = 25.0
        resolution = (1920, 1080)

        def __init__(self, *args, **kwargs):
            self.ffprobe_data = {"format": {}}
            self._streams = [{
                "codec_type": "video",
                "r_frame_rate": "25/1",
                "width": 1920,
                "height": 1080,
            }]
            self.options_init = {"fps": 25, "font": __file__}
            self.filters = {"drawtext": []}

        def render(self, *args, **kwargs):
            filters.extend(self.filters["drawtext"])

    monkeypatch.setattr(
        otio_burnin, "get_drawtext_kwargs", _get_drawtext_kwargs
    )
    monkeypatch.setattr(otio_burnin, "ModifiedBurnins", _Burnins)
    otio_burnin.burnins_from_data(
        "input.mov",
        "output.mov",
        {
            "frame_start": 1001,
            "frame_end": 1030,
            "frame_start_tc": frame_start_tc,
        },
        codec_data=["-codec:v", "png"],
        burnin_values={"bottom_left": value},
    )
    return filters, size_texts


def _expand_text(drawtext, frame):
    """Text 'drawtext' shows on a frame, with its 'eif' expressions."""
    text = re.search(r":text='(.*)'$", drawtext).group(1)
    text = text.replace("\\:", ":").replace("\\,", ",")

    def _eval(match):
        value = eval(
            match.group(1),
            {"n": frame, "mod": lambda a, b: a - b * math.floor(a / b)},
        )
        return str(int(value)).zfill(int(match.group(2)))

    return re.sub(r"%\{eif:(.+?):d:(\d+)\}", _eval, text)


@pytest.mark.parametrize("value, frame_start_tc, expected", [
    (
        "{current_frame} TC {timecode}",
        "00:00:40:01",
        {0: "1001 TC 00:00:40:01", 24: "1025 TC 00:00:41:00"},
    ),
    (
        "{timecode} | {current_frame} end",
        "00:59:59:24",
        {0: "00:59:59:24 | 1001 end", 1: "01:00:00:00 | 1002 end"},
    ),
])
def test_current_frame_next_to_timecode(
    otio_burnin, monkeypatch, value, frame_start_tc, expected
):
    """Frame number and timecode count up together in the same text."""
    filters, size_texts = _burnin_filters(
        otio_burnin, monkeypatch, value, frame_start_tc
    )

    (drawtext,) = filters
    assert "timecode=" not in drawtext
    for frame, text in expected.items():
        assert _expand_text(drawtext, frame) == text
    # Box size is measured on a sample text, not on the expressions
    assert size_texts == [
        value
        .replace("{current_frame}", "8888")
        .replace("{timecode}", frame_start_tc)
    ]


def test_timecode_without_current_frame(otio_burnin, monkeypatch):
    """Timecode alone is still drawn by the 'drawtext' timecode option."""
    filters, _ = _burnin_filters(
        otio_burnin, monkeypatch, "TC {timecode}", "00:00:40:01"
    )

    (drawtext,) = filters
    assert drawtext.startswith(
        "drawtext=timecode=\\'00:00:40:01\\':timecode_rate=25.00:"
    )
    assert drawtext.endswith(":text='TC '")
