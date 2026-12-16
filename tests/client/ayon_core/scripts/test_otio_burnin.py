"""Burnins are compared frame by frame with references drawn from the
expected text as plain static text.
"""
from __future__ import annotations

import json
import shutil
import struct
import subprocess
from pathlib import Path

import pytest

from ayon_core.lib import ToolNotFoundError, get_ffmpeg_tool_args
from ayon_core.resources import get_liberation_font_path
from ayon_core.scripts.otio_burnin import (
    _fill_template,
    _get_font_metrics,
    _timecode_to_frames,
    _get_source_timecode,
    burnins_from_data,
)


def _ffmpeg_available() -> bool:
    try:
        get_ffmpeg_tool_args("ffmpeg")
        get_ffmpeg_tool_args("ffprobe")
    except ToolNotFoundError:
        return False
    return True


requires_ffmpeg = pytest.mark.skipif(
    not _ffmpeg_available(), reason="ffmpeg is not available"
)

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


def _ffmpeg(*args: str, cwd: Path | None = None) -> str:
    process = subprocess.run(
        get_ffmpeg_tool_args("ffmpeg", "-hide_banner", "-y", *args),
        capture_output=True,
        text=True,
        cwd=cwd,
    )
    assert process.returncode == 0, process.stderr
    return process.stdout


def _frame_hashes(path: Path) -> list[str]:
    output = _ffmpeg("-i", str(path), "-map", "0:v", "-f", "framemd5", "-")
    return [
        line.split()[-1]
        for line in output.splitlines()
        if not line.startswith("#")
    ]


def _changed_area(
    path: Path, reference_path: Path, width: int, height: int
) -> list[tuple[int, int, int, int]]:
    """Bounding boxes (top, bottom, left, right) of changed pixels in the
    frame's quarters.
    """
    frames = []
    for frame_path in (path, reference_path):
        process = subprocess.run(
            get_ffmpeg_tool_args(
                "ffmpeg", "-v", "error", "-i", str(frame_path),
                "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-",
            ),
            capture_output=True,
            check=True,
        )
        frames.append(process.stdout)
    output, reference = frames
    areas = []
    for top, bottom in ((0, height // 2), (height // 2, height)):
        for left, right in ((0, width // 2), (width // 2, width)):
            points = [
                (y, x)
                for y in range(top, bottom)
                for x in range(left, right)
                if output[y * width + x] != reference[y * width + x]
            ]
            if points:
                ys = [y for y, _ in points]
                xs = [x for _, x in points]
                areas.append((min(ys), max(ys), min(xs), max(xs)))
    return areas


def _timecode(frame: int, rate: int) -> str:
    return (
        f"{frame // (rate * 3600):02d}:{frame // (rate * 60) % 60:02d}:"
        f"{frame // rate % 60:02d}:{frame % rate:02d}"
    )


def _assert_frames(
    tmp_path: Path,
    input_path: Path,
    output_path: Path,
    expected_texts: dict[int, dict[str, str]],
    **kwargs,
) -> None:
    """Frames of the output match static burnins of the expected texts."""
    hashes = _frame_hashes(output_path)
    for frame_index, texts in expected_texts.items():
        reference_path = tmp_path / f"reference{output_path.suffix}"
        burnins_from_data(
            str(input_path),
            str(reference_path),
            {},
            burnin_values=texts,
            options=OPTIONS,
            **kwargs,
        )
        assert hashes[frame_index] == _frame_hashes(reference_path)[
            frame_index
        ], f"Frame {frame_index} does not show {texts}"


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


@requires_ffmpeg
def test_values_per_frame(tmp_path):
    """Frame numbers, timecodes and listed values land on their frame.

    The input's real frame rate (24000/1001) differs from the burnin fps and
    mkv stores timestamps in milliseconds.
    """
    input_path = tmp_path / "input.mkv"
    _ffmpeg(
        "-f", "lavfi", "-i", "color=c=gray:s=320x180:r=24000/1001",
        "-frames:v", "30", "-codec:v", "ffv1", str(input_path),
    )
    output_path = tmp_path / "output.mkv"
    burnins_from_data(
        str(input_path),
        str(output_path),
        {
            "frame_start": 1001,
            "frame_end": 1030,
            "focal": [f"{35 + idx * 0.5}" for idx in range(30)],
        },
        burnin_values={
            "top_left": "{focal} mm {current_frame}",
            "bottom_left": "{current_frame} TC {timecode} end",
            "bottom_centered": "{timecode} | {current_frame}",
        },
        options={**OPTIONS, "fps": 23.976},
    )

    _assert_frames(
        tmp_path,
        input_path,
        output_path,
        {
            frame_index: {
                "top_left": f"{35 + frame_index * 0.5} mm {frame}",
                "bottom_left": f"{frame} TC {_timecode(frame, 24)} end",
                "bottom_centered": f"{_timecode(frame, 24)} | {frame}",
            }
            for frame_index, frame in (
                (idx, 1001 + idx) for idx in (0, 1, 16, 17, 29)
            )
        },
    )


@requires_ffmpeg
def test_values_per_frame_with_line_breaks(tmp_path):
    """A listed value with a line break is drawn on two lines."""
    input_path = tmp_path / "input.mkv"
    _ffmpeg(
        "-f", "lavfi", "-i", "color=c=gray:s=320x180:r=24",
        "-frames:v", "2", "-codec:v", "ffv1", str(input_path),
    )
    output_path = tmp_path / "output.mkv"
    burnins_from_data(
        str(input_path),
        str(output_path),
        {"comment": ["a", "b\nc"]},
        burnin_values={"top_left": "{comment}"},
        options=OPTIONS,
    )

    _assert_frames(
        tmp_path,
        input_path,
        output_path,
        {0: {"top_left": "a"}, 1: {"top_left": "b\nc"}},
    )


@requires_ffmpeg
def test_frame_gaps(tmp_path):
    """Frame numbers of a render with gaps, timecodes follow them."""
    input_path = tmp_path / "input.mkv"
    _ffmpeg(
        "-f", "lavfi", "-i", "color=c=gray:s=320x180:r=24",
        "-frames:v", "3", "-codec:v", "ffv1", str(input_path),
    )
    output_path = tmp_path / "output.mkv"
    frames = [1003, 1005, 1010]
    burnins_from_data(
        str(input_path),
        str(output_path),
        {"frame_start": 1001, "frame_end": 1010, "current_frame": frames},
        burnin_values={"bottom_left": "{current_frame} {timecode}"},
        options=OPTIONS,
    )

    _assert_frames(
        tmp_path,
        input_path,
        output_path,
        {
            frame_index: {"bottom_left": f"{frame} {_timecode(frame, 24)}"}
            for frame_index, frame in enumerate(frames)
        },
    )


@requires_ffmpeg
def test_right_aligned_values_per_frame(tmp_path):
    """A right aligned listed value stays at the right offset."""
    input_path = tmp_path / "input.mkv"
    _ffmpeg(
        "-f", "lavfi", "-i", "color=c=gray:s=320x180:r=24",
        "-frames:v", "3", "-codec:v", "ffv1", str(input_path),
    )
    output_path = tmp_path / "output.mkv"
    focal_lengths = ["35", "50", "70.5"]
    burnins_from_data(
        str(input_path),
        str(output_path),
        {"focal": focal_lengths},
        burnin_values={"top_right": "{focal} mm"},
        options=OPTIONS,
    )

    _assert_frames(
        tmp_path,
        input_path,
        output_path,
        {
            frame_index: {"top_right": f"{focal} mm"}
            for frame_index, focal in enumerate(focal_lengths)
        },
    )


@requires_ffmpeg
def test_drop_frame_source_timecode_and_audio(tmp_path):
    """Drop frame source timecode skips frames like ffmpeg, audio is kept."""
    input_path = tmp_path / "input.mov"
    _ffmpeg(
        "-f", "lavfi", "-i", "color=c=gray:s=320x180:r=30000/1001",
        "-f", "lavfi", "-i", "sine=d=1",
        "-frames:v", "4", "-codec:v", "png", "-codec:a", "pcm_s16le",
        "-timecode", "00:00:59;28", str(input_path),
    )
    output_path = tmp_path / "output.mov"
    burnins_from_data(
        str(input_path),
        str(output_path),
        {},
        burnin_values={"top_left": "{source_timecode}"},
        options=OPTIONS,
    )

    _assert_frames(
        tmp_path,
        input_path,
        output_path,
        {
            frame_index: {"top_left": timecode}
            for frame_index, timecode in enumerate((
                "00:00:59;28", "00:00:59;29", "00:01:00;02", "00:01:00;03"
            ))
        },
    )
    process = subprocess.run(
        get_ffmpeg_tool_args(
            "ffprobe", "-v", "error", "-select_streams", "a",
            "-show_entries", "stream=codec_name", "-of", "json",
            str(output_path),
        ),
        capture_output=True,
        text=True,
        check=True,
    )
    streams = json.loads(process.stdout)["streams"]
    assert [stream["codec_name"] for stream in streams] == ["pcm_s16le"]


@requires_ffmpeg
def test_box_touches_offsets(tmp_path):
    """Boxes start at the offsets. The font's ascent and descent count as
    padding, the rest of the padding is added around the line.
    """
    input_path = tmp_path / "input.mkv"
    _ffmpeg(
        "-f", "lavfi", "-i", "color=c=gray:s=320x180:r=24",
        "-frames:v", "1", "-pix_fmt", "bgr0", "-codec:v", "ffv1",
        str(input_path),
    )
    output_path = tmp_path / "output.mkv"
    burnins_from_data(
        str(input_path),
        str(output_path),
        {},
        # Kerned 'Tg' is placed by its drawn width
        burnin_values={"top_left": "Tg", "bottom_right": "Tg"},
        options={
            **OPTIONS,
            "font_size": 42,
            "bg_opacity": 1.0,
            "bg_padding": 15,
            "x_offset": 7,
            "y_offset": 3,
        },
    )

    # Liberation Sans at 42 px: ascent 39, descent 9, so no padding above
    #   the line and 15 - 9 below it
    box_height = 39 + 9 + 6
    (top, bottom, left, _), (top_2, bottom_2, _, right_2) = _changed_area(
        output_path, input_path, 320, 180
    )
    assert (top, bottom, left) == (3, 3 + box_height - 1, 7)
    assert (top_2, bottom_2, right_2) == (
        180 - 3 - box_height, 180 - 3 - 1, 320 - 7 - 1
    )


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


@requires_ffmpeg
def test_dfont_burnins(tmp_path):
    """Burnins with a '.dfont' look the same as with its font file."""
    input_path = tmp_path / "input.mkv"
    _ffmpeg(
        "-f", "lavfi", "-i", "color=c=gray:s=320x180:r=24",
        "-frames:v", "1", "-codec:v", "ffv1", str(input_path),
    )
    dfont_path = tmp_path / "font.dfont"
    _make_dfont([get_liberation_font_path()], dfont_path)
    hashes = []
    for font_path in (get_liberation_font_path(), str(dfont_path)):
        output_path = tmp_path / f"{Path(font_path).suffix[1:]}.mkv"
        burnins_from_data(
            str(input_path),
            str(output_path),
            {},
            burnin_values={"top_left": "Tg", "bottom_right": "Tg"},
            options={**OPTIONS, "font": font_path, "bg_padding": 15},
        )
        hashes.append(_frame_hashes(output_path))
    assert hashes[0] == hashes[1]


@requires_ffmpeg
@pytest.mark.parametrize("text", ["Tg", "Tg\nTg"])
def test_bottom_box_touches_offset(tmp_path, text):
    """The bottom box ends at the offset for any line height.

    Liberation Sans' lines at 80 px are 92 px high, 2 px more than its
    ascent and descent because of the font's line gap.
    """
    input_path = tmp_path / "input.mkv"
    _ffmpeg(
        "-f", "lavfi", "-i", "color=c=gray:s=320x360:r=24",
        "-frames:v", "1", "-pix_fmt", "bgr0", "-codec:v", "ffv1",
        str(input_path),
    )
    output_path = tmp_path / "output.mkv"
    burnins_from_data(
        str(input_path),
        str(output_path),
        {},
        burnin_values={"bottom_left": text},
        options={
            **OPTIONS,
            "font_size": 80,
            "bg_opacity": 1.0,
            "bg_padding": 0,
            "y_offset": 3,
        },
    )

    areas = _changed_area(output_path, input_path, 320, 360)
    top = min(area[0] for area in areas)
    bottom = max(area[1] for area in areas)
    assert (top, bottom) == (360 - 3 - 92 * len(text.split("\n")), 360 - 4)


@requires_ffmpeg
def test_text_is_drawn_literally(tmp_path):
    """Characters special to ffmpeg are drawn as they are."""
    text = "50% a:b, c;d [e] 'f' \\g %{n} \u00e9\u6f22"
    input_path = tmp_path / "input.mkv"
    _ffmpeg(
        "-f", "lavfi", "-i", "color=c=gray:s=640x180:r=24",
        "-frames:v", "1", "-codec:v", "ffv1", str(input_path),
    )
    output_path = tmp_path / "output.mkv"
    burnins_from_data(
        str(input_path),
        str(output_path),
        {"comment": text},
        burnin_values={"top_left": "{comment}"},
        options={**OPTIONS, "bg_color": None, "bg_padding": 0},
    )

    # Reference reads the text from a file without any escaping
    shutil.copy(get_liberation_font_path(), tmp_path / "font.ttf")
    (tmp_path / "text.txt").write_text(text, encoding="utf-8")
    _ffmpeg(
        "-i", "input.mkv",
        "-filter:v", (
            "drawtext=fontfile=font.ttf:textfile=text.txt:expansion=none"
            ":fontsize=20:fontcolor=#FFFFFF@1.0:y_align=font:x=5:y=5"
        ),
        "-codec:v", "ffv1", "reference.mkv",
        cwd=tmp_path,
    )
    assert _frame_hashes(output_path) == _frame_hashes(
        tmp_path / "reference.mkv"
    )


@requires_ffmpeg
def test_image_sequence(tmp_path):
    """Output frames are numbered like the input frames."""
    _ffmpeg(
        "-f", "lavfi", "-i", "color=c=gray:s=320x180:r=24",
        "-frames:v", "3", "-start_number", "1001",
        str(tmp_path / "input.%04d.png"),
    )
    burnins_from_data(
        str(tmp_path / "input.%04d.png"),
        str(tmp_path / "input.%04d_burnin.png"),
        {"frame_start": 1001, "frame_end": 1003},
        burnin_values={"bottom_right": "{current_frame}"},
        options={**OPTIONS, "fps": 24},
        full_input_path=str(tmp_path / "input.1001.png"),
        first_frame=1001,
    )

    assert sorted(path.name for path in tmp_path.glob("*_burnin.png")) == [
        "input.1001_burnin.png",
        "input.1002_burnin.png",
        "input.1003_burnin.png",
    ]
