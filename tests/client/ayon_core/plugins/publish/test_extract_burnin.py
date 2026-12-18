"""Burnins are checked without ffmpeg.

ffmpeg and ffprobe are replaced by a fake that keeps the burnin command. The
text 'drawtext' would draw on each frame is read back from the command like
ffmpeg reads it: the filtergraph and 'sendcmd' escaping is undone, commands
are applied at their time and '%{eif:...}' expansions are evaluated.
"""
from __future__ import annotations

import ast
import math
import operator
import re
import struct
import tempfile
from pathlib import Path
from typing import Any

import pytest

from ayon_core.lib import convert_ffprobe_fps_to_float
from ayon_core.plugins.publish import extract_burnin
from ayon_core.plugins.publish.extract_burnin import (
    _fill_template,
    _get_font_metrics,
    _get_source_timecode,
    _timecode_to_frames,
    burnins_from_data,
)
from ayon_core.resources import get_liberation_font_path

OPTIONS = {
    "font_size": 20,
    "font_color": "#FFFFFF",
    "opacity": 1.0,
    "bg_color": "#000000",
    "bg_opacity": 0.5,
    "bg_padding": 5,
    "x_offset": 5,
    "y_offset": 5,
}
WHITESPACES = " \n\t\r"
OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}
FUNCTIONS = {
    "trunc": math.trunc,
    "mod": lambda value, divisor: (
        value - divisor * math.floor(value / divisor)
    ),
}


def _get_token(text: str, pos: int, terms: str) -> tuple[str, int]:
    """Token at 'pos' and the position after it, like 'av_get_token'.

    A backslash keeps the next character, single quotes keep what is
    between them, whitespace around the token is dropped.
    """
    while pos < len(text) and text[pos] in WHITESPACES:
        pos += 1
    output = ""
    literal_end = 0
    while pos < len(text) and text[pos] not in terms:
        char = text[pos]
        if char == "\\" and pos + 1 < len(text):
            output += text[pos + 1]
            pos += 2
            literal_end = len(output)
        elif char == "'":
            end = text.find("'", pos + 1)
            if end < 0:
                end = len(text)
            output += text[pos + 1:end]
            pos = end + 1
            literal_end = len(output)
        else:
            output += char
            pos += 1
    stripped = output.rstrip(WHITESPACES)
    return output[:max(len(stripped), literal_end)], pos


def _parse_filtergraph(graph: str) -> dict[str, dict[str, str]]:
    """Options of each filter in a filter chain by the filter's name."""
    filters = {}
    pos = 0
    while pos < len(graph):
        name_end = graph.index("=", pos)
        name = graph[pos:name_end]
        args, pos = _get_token(graph, name_end + 1, "[],;")
        options = {}
        args_pos = 0
        while args_pos < len(args):
            key_end = args.index("=", args_pos)
            value, value_end = _get_token(args, key_end + 1, ":")
            options[args[args_pos:key_end]] = value
            args_pos = value_end + 1
        filters[name] = options
        # Skip the ',' between filters
        pos += 1
    return filters


def _parse_commands(content: str) -> list[tuple[float, str, str]]:
    """Time, target and text of the 'text' commands of a 'sendcmd' file."""
    commands = []
    pattern = re.compile(r"\s*(\S+)\s+(\S+)\s+text\s+")
    pos = 0
    while match := pattern.match(content, pos):
        text, pos = _get_token(content, match.end(), " \f\t\n\r,;")
        assert content[pos] == ";"
        pos += 1
        commands.append((float(match[1]), match[2], text))
    assert not content[pos:].strip()
    return commands


def _evaluate(node: ast.AST, frame_index: int) -> float:
    """Value of an ffmpeg expression parsed as Python."""
    if isinstance(node, ast.Expression):
        return _evaluate(node.body, frame_index)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name) and node.id == "n":
        return frame_index
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_evaluate(node.operand, frame_index)
    if isinstance(node, ast.BinOp):
        return OPERATORS[type(node.op)](
            _evaluate(node.left, frame_index),
            _evaluate(node.right, frame_index),
        )
    if isinstance(node, ast.Call):
        return FUNCTIONS[node.func.id](
            *(_evaluate(arg, frame_index) for arg in node.args)
        )
    raise ValueError(f"Unexpected expression: {ast.dump(node)}")


def _expand(text: str, frame_index: int) -> str:
    """Text 'drawtext' draws on the frame, with 'expansion=normal'."""
    output = ""
    pos = 0
    while pos < len(text):
        if text[pos] == "\\" and pos + 1 < len(text):
            output += text[pos + 1]
            pos += 2
        elif text.startswith("%{", pos):
            end = text.index("}", pos)
            function, expression, *format_args = text[pos + 2:end].split(":")
            assert function == "eif" and format_args[0] == "d"
            value = int(_evaluate(
                ast.parse(expression, mode="eval"), frame_index
            ))
            width = int(format_args[1]) if len(format_args) > 1 else 0
            output += f"{value:0{width}d}"
            pos = end + 1
        else:
            output += text[pos]
            pos += 1
    return output


def _ffprobe_data(rate: str = "24/1", **stream: Any) -> dict[str, Any]:
    return {
        "streams": [{
            "codec_type": "video",
            "width": 320,
            "height": 180,
            "r_frame_rate": rate,
            **stream,
        }],
        "format": {},
    }


class _FakeFFmpeg:
    """Stands in for ffmpeg and ffprobe, keeps the burnin command."""

    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path = tmp_path
        self.ffprobe_data = _ffprobe_data()
        self.args: list[str] = []
        self.commands = ""

    def run_subprocess(self, args: list[str], logger: Any = None) -> None:
        self.args = list(args)
        for path in self.tmp_path.glob("ayon_burnin_*.txt"):
            # Bytes as they are, ffmpeg does not translate line endings
            self.commands = path.read_bytes().decode("utf-8")
        output_path = args[-1]
        if "%" in output_path:
            start_number = args[len(args) - 1 - args[::-1].index(
                "-start_number"
            ) + 1]
            output_path = output_path % int(start_number)
        Path(output_path).touch()

    @property
    def filters(self) -> dict[str, dict[str, str]]:
        return _parse_filtergraph(
            self.args[self.args.index("-filter:v") + 1]
        )

    def texts(self, frame_count: int) -> list[dict[str, str]]:
        """Text drawn at each position on each frame."""
        rate = convert_ffprobe_fps_to_float(
            self.ffprobe_data["streams"][0]["r_frame_rate"]
        )
        texts = {
            name.split("@", 1)[1]: options["text"]
            for name, options in self.filters.items()
            if name.startswith("drawtext@")
        }
        commands = _parse_commands(self.commands)
        frames = []
        for frame_index in range(frame_count):
            for seconds, target, text in commands:
                if seconds <= frame_index / rate:
                    texts[target.split("@", 1)[1]] = text
            frames.append({
                position: _expand(text, frame_index)
                for position, text in texts.items()
            })
        return frames


@pytest.fixture
def ffmpeg(monkeypatch, tmp_path) -> _FakeFFmpeg:
    fake = _FakeFFmpeg(tmp_path)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    for name, value in {
        "get_ffprobe_data": lambda *args, **kwargs: fake.ffprobe_data,
        "get_ffmpeg_tool_args": lambda tool, *args: [tool, *args],
        "get_ffmpeg_format_args": lambda *args, **kwargs: [],
        "get_ffmpeg_codec_args": lambda *args, **kwargs: [],
        "run_subprocess": fake.run_subprocess,
    }.items():
        monkeypatch.setattr(extract_burnin, name, value)
    return fake


def _burnins(
    tmp_path: Path,
    data: dict[str, Any],
    burnin_values: dict[str, str],
    options: dict[str, Any] | None = None,
) -> None:
    burnins_from_data(
        str(tmp_path / "input.mov"),
        str(tmp_path / "output.mov"),
        data,
        burnin_values=burnin_values,
        options={**OPTIONS, **(options or {})},
    )


def _timecode(frame: int, rate: int) -> str:
    return (
        f"{frame // (rate * 3600):02d}:{frame // (rate * 60) % 60:02d}:"
        f"{frame // rate % 60:02d}:{frame % rate:02d}"
    )


def test_timecode_to_frames():
    assert _timecode_to_frames("01:00:00:00", 24) == (86400, False)
    assert _timecode_to_frames("00:01:00;02", 30) == (1800, True)
    assert _timecode_to_frames("00:10:00;00", 30) == (17982, True)
    # Drop frame exists only for multiples of 30000/1001
    assert _timecode_to_frames("00:00:01;00", 25) == (25, False)


def test_source_timecode():
    """Timecode tags are read like ffmpeg reads them."""
    stream = {"tags": {"timecode": "01:00:00:00.5"}}
    assert _get_source_timecode({}, stream) == "01:00:00:00"
    stream = {"tags": {"timecode": "1:2:3"}}
    assert _get_source_timecode({}, stream) is None
    container = {"format": {"tags": {"timecode": "00:00:59;28"}}}
    assert _get_source_timecode(container, stream) == "00:00:59;28"


def test_fill_template():
    data = {
        "comment": "50% \\o/",
        "frame": [1, 2],
        "focal": [35, 50.5, 70],
        "nested": {"key": "value"},
    }
    assert _fill_template("{nested[key]} {missing} {missing:.2f}", data) == [
        "value N/A N/A"
    ]
    # Text is escaped for 'drawtext' expansion
    assert _fill_template("{comment}", data) == ["50\\% \\\\o/"]
    # Lists are values per frame, shorter lists keep their last value
    assert _fill_template("{frame} {focal:.1f}", data) == [
        "1 35.0",
        "2 50.5",
        "2 70.0",
    ]


def test_values_per_frame(ffmpeg, tmp_path):
    """Frame numbers, timecodes and listed values land on their frame.

    The input's real frame rate (24000/1001) differs from the burnin fps.
    """
    ffmpeg.ffprobe_data = _ffprobe_data("24000/1001")
    _burnins(
        tmp_path,
        {
            "frame_start": 1001,
            "frame_end": 1030,
            "focal": [f"{35 + idx * 0.5}" for idx in range(30)],
        },
        {
            "top_left": "{focal} mm {current_frame}",
            "bottom_left": "{current_frame} TC {timecode} end",
            "bottom_centered": "{timecode} | {current_frame}",
        },
        {"fps": 23.976},
    )

    frames = ffmpeg.texts(30)
    for frame_index in (0, 1, 16, 17, 29):
        frame = 1001 + frame_index
        assert frames[frame_index] == {
            "top_left": f"{35 + frame_index * 0.5} mm {frame}",
            "bottom_left": f"{frame} TC {_timecode(frame, 24)} end",
            "bottom_centered": f"{_timecode(frame, 24)} | {frame}",
        }


def test_values_per_frame_with_line_breaks(ffmpeg, tmp_path):
    """A listed value with a line break is drawn on two lines."""
    _burnins(tmp_path, {"comment": ["a", "b\nc"]}, {"top_left": "{comment}"})

    assert ffmpeg.texts(2) == [{"top_left": "a"}, {"top_left": "b\nc"}]


def test_frame_gaps(ffmpeg, tmp_path):
    """Frame numbers of a render with gaps, timecodes follow them."""
    frames = [1003, 1005, 1010]
    _burnins(
        tmp_path,
        {"frame_start": 1001, "frame_end": 1010, "current_frame": frames},
        {"bottom_left": "{current_frame} {timecode}"},
    )

    assert ffmpeg.texts(3) == [
        {"bottom_left": f"{frame} {_timecode(frame, 24)}"}
        for frame in frames
    ]


def test_drop_frame_source_timecode_and_audio(ffmpeg, tmp_path):
    """Drop frame source timecode skips frames like ffmpeg, audio is kept."""
    ffmpeg.ffprobe_data = _ffprobe_data(
        "30000/1001", tags={"timecode": "00:00:59;28"}
    )
    ffmpeg.ffprobe_data["streams"].append({"codec_type": "audio"})
    _burnins(tmp_path, {}, {"top_left": "{source_timecode}"})

    assert [frame["top_left"] for frame in ffmpeg.texts(4)] == [
        "00:00:59;28", "00:00:59;29", "00:01:00;02", "00:01:00;03"
    ]
    codec_index = ffmpeg.args.index("-codec:a")
    assert ffmpeg.args[codec_index + 1] == "copy"


def test_box_padding_and_offsets(ffmpeg, tmp_path):
    """Boxes start at the offsets, bottom boxes by ffmpeg's line height.

    Liberation Sans at 42 px has an ascent of 39 and a descent of 9 px,
    they count as padding: none is added above the line, 15 - 9 below it.
    """
    _burnins(
        tmp_path,
        {},
        {"top_left": "Tg", "bottom_right": "Tg"},
        {"font_size": 42, "bg_padding": 15, "x_offset": 7, "y_offset": 3},
    )

    filters = ffmpeg.filters
    top_left = filters["drawtext@top_left"]
    bottom_right = filters["drawtext@bottom_right"]
    assert (top_left["x"], top_left["y"]) == ("22", "3")
    assert top_left["boxborderw"] == "0|15|6|15"
    # 'th' is the height ffmpeg draws the box with, the font's line height
    assert bottom_right["y"] == "h-th-9"
    assert "w-tw-22" in bottom_right["x"]


@pytest.mark.parametrize(
    "text",
    [
        "50% a:b, c;d [e] 'f' \\g %{n} \u00e9\u6f22",
        "it's '' \\' end\\",
        "C:\\path\\to %% %{pts} %{eif:n:d}",
        "first\nsecond\ttab",
        "  spaces  ",
        "\U0001f468\u200d\U0001f469\u200d\U0001f467 \U0001f1e8\U0001f1ff",
    ],
    ids=["specials", "quotes", "expansions", "whitespace", "spaces", "emoji"],
)
def test_text_is_drawn_literally(ffmpeg, tmp_path, text):
    """Characters special to ffmpeg are drawn as they are, also when the
    text is set per frame.
    """
    _burnins(
        tmp_path,
        {"comment": text, "comments": ["x", text]},
        {"top_left": "{comment}", "bottom_left": "{comments}"},
    )

    assert ffmpeg.texts(2)[1] == {"top_left": text, "bottom_left": text}


def test_image_sequence(ffmpeg, tmp_path):
    """Output frames are numbered like the input frames."""
    burnins_from_data(
        str(tmp_path / "input.%04d.png"),
        str(tmp_path / "input.%04d_burnin.png"),
        {"frame_start": 1001, "frame_end": 1003},
        burnin_values={"bottom_right": "{current_frame}"},
        options={**OPTIONS, "fps": 24},
        full_input_path=str(tmp_path / "input.1001.png"),
        first_frame=1001,
    )

    input_index = ffmpeg.args.index("-i")
    assert ffmpeg.args[input_index - 4:input_index] == [
        "-framerate", "24", "-start_number", "1001"
    ]
    # The output numbering starts at the first frame too
    output_index = ffmpeg.args.index("-start_number", input_index)
    assert ffmpeg.args[output_index + 1] == "1001"
    assert [frame["bottom_right"] for frame in ffmpeg.texts(3)] == [
        "1001", "1002", "1003"
    ]


@pytest.mark.parametrize(
    "font_size, expected",
    [(42, (39, 9)), (95, (86, 21)), (118, (107, 25))],
)
def test_font_metrics_like_freetype(font_size, expected):
    """Metrics are scaled in fixed point like FreeType does.

    Liberation Sans' ascent of 1854 units is 86.001 px at 95 px as a float,
    FreeType makes it exactly 86 px.
    """
    assert _get_font_metrics(
        get_liberation_font_path(), font_size
    ) == expected


TYPE1_HEADER = (
    b"%!PS-AdobeFont-1.0: Test 001\n"
    b"/FontMatrix [0.001 0 0 0.001 0 0] readonly def\n"
    b"/FontBBox {-210 -299 1032 1075} readonly def\n"
    b"currentfile eexec\n"
)


def _make_pfb(header: bytes) -> bytes:
    """'.pfb' with the clear text segment only."""
    return b"\x80\x01" + struct.pack("<I", len(header)) + header + b"\x80\x03"


def _make_dfont(font_paths: list[str], path: Path) -> None:
    """'.dfont' with an 'sfnt' resource per font."""
    data = b""
    references = b""
    for idx, font_path in enumerate(font_paths):
        font = Path(font_path).read_bytes()
        references += struct.pack(">hHII", 128 + idx, 0xFFFF, len(data), 0)
        data += struct.pack(">I", len(font)) + font
    type_list = struct.pack(">H4sHH", 0, b"sfnt", len(font_paths) - 1, 10)
    map_length = 28 + len(type_list) + len(references)
    header = struct.pack(">IIII", 256, 256 + len(data), len(data), map_length)
    path.write_bytes(
        header + bytes(240) + data
        + header + bytes(8) + struct.pack(">HH", 28, map_length)
        + type_list + references
    )


@pytest.mark.parametrize(
    "header, expected",
    [
        # Values ffmpeg 7.1 gives for URW's Nimbus Sans with this header
        (TYPE1_HEADER, [(46, 13), (103, 29)]),
        # Box rounded to whole units, 2000 units per em
        (
            TYPE1_HEADER.replace(
                b"{-210 -299 1032 1075}", b"[-210 -299.5 1032 1074.5]"
            ).replace(b"0.001 0 0 0.001", b"0.0005 0 0 0.0005"),
            [(23, 7), (52, 15)],
        ),
    ],
    ids=["nimbus_sans", "rounded_box"],
)
def test_font_metrics_type1(tmp_path, header, expected):
    """Type 1 fonts are measured from their '/FontBBox'."""
    for name, content in (
        ("font.pfa", header),
        ("font.pfb", _make_pfb(header)),
    ):
        path = tmp_path / name
        path.write_bytes(content)
        assert [
            _get_font_metrics(str(path), font_size)
            for font_size in (42, 95)
        ] == expected, name


def test_font_metrics_dfont(tmp_path):
    """A '.dfont' is measured like the font it contains."""
    font_path = get_liberation_font_path()
    dfont_path = tmp_path / "font.dfont"
    _make_dfont([font_path], dfont_path)
    for font_size in (20, 42, 95, 118):
        assert _get_font_metrics(
            str(dfont_path), font_size
        ) == _get_font_metrics(font_path, font_size)
