"""Burn text into review media with ffmpeg 'drawtext'.

Each position draws a template filled with publish data. Values that change
per frame are drawn by ffmpeg: the frame number and timecodes with
expressions on the frame index, lists of values (e.g. an animated focal
length) with 'sendcmd' commands.
"""
from __future__ import annotations

import logging
import os
import re
import string
import struct
import tempfile
from collections.abc import Mapping, Sequence
from typing import Any, BinaryIO

from ayon_core.lib import (
    Logger,
    StringTemplate,
    convert_ffprobe_fps_to_float,
    convert_ffprobe_fps_value,
    get_ffmpeg_codec_args,
    get_ffmpeg_format_args,
    get_ffmpeg_tool_args,
    get_ffprobe_data,
    run_subprocess,
)
from ayon_core.resources import get_liberation_font_path

MISSING_KEY_VALUE = "N/A"
POSITIONS = (
    "top_left",
    "top_centered",
    "top_right",
    "bottom_left",
    "bottom_centered",
    "bottom_right",
)
DEFAULT_OPTIONS: dict[str, Any] = {
    "font_size": 42,
    "font_color": "white",
    "opacity": 1.0,
    "bg_color": "black",
    "bg_opacity": 0.5,
    "bg_padding": 5,
    "x_offset": 5,
    "y_offset": 5,
}


class _Expansion(str):
    """Text that 'drawtext' expands itself, e.g. '%{eif:n+1001:d:4}'."""


class _Missing:
    """Value of a key missing in the data."""

    def __format__(self, format_spec: str) -> str:
        return MISSING_KEY_VALUE

    def __str__(self) -> str:
        return MISSING_KEY_VALUE

    __repr__ = __str__


class _TemplateFormatter(string.Formatter):
    """Fill a burnin template as 'drawtext' text for one frame.

    Missing keys are filled with 'N/A'. A list value has a value per frame,
    the longest list is stored in 'frame_count'. Expansions are kept as they
    are, all other text is escaped so 'drawtext' draws it literally.
    """

    def __init__(self) -> None:
        super().__init__()
        self.frame_index = 0
        self.frame_count = 1
        self._expansions: list[str] = []

    def format_text(self, template: str, data: Mapping[str, Any]) -> str:
        self._expansions = []
        text = self.vformat(template, (), data)
        text = text.replace("\\", "\\\\").replace("%", "\\%")
        for idx, expansion in enumerate(self._expansions):
            text = text.replace(f"\0{idx}\0", expansion)
        return text

    def get_field(
        self, field_name: str, args: Sequence[Any], kwargs: Mapping[str, Any]
    ) -> tuple[Any, str]:
        try:
            value, key = super().get_field(field_name, args, kwargs)
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            return _Missing(), field_name

        if isinstance(value, list):
            self.frame_count = max(self.frame_count, len(value))
            index = min(self.frame_index, len(value) - 1)
            value = value[index] if value else ""
        return value, key

    def format_field(self, value: Any, format_spec: str) -> str:
        if isinstance(value, _Expansion):
            self._expansions.append(value)
            return f"\0{len(self._expansions) - 1}\0"
        try:
            return str(super().format_field(value, format_spec))
        except (TypeError, ValueError):
            return MISSING_KEY_VALUE


def _fill_template(template: str, data: Mapping[str, Any]) -> list[str]:
    """Text per frame, a single item when it is the same on every frame."""
    formatter = _TemplateFormatter()
    texts = [formatter.format_text(template, data)]
    for frame_index in range(1, formatter.frame_count):
        formatter.frame_index = frame_index
        texts.append(formatter.format_text(template, data))
    return texts


def _quote(value: str) -> str:
    """Quote a value for ffmpeg's option and 'sendcmd' parsing."""
    return "'" + value.replace("'", "'\\''") + "'"


def _filter(name: str, options: dict[str, str]) -> str:
    """Filter with options escaped for the filtergraph."""
    args = ":".join(f"{key}={_quote(value)}" for key, value in options.items())
    for char in "\\'[],;":
        args = args.replace(char, "\\" + char)
    return f"{name}={args}"


def _timecode_to_frames(timecode: str, rate: int) -> tuple[int, bool]:
    """Frame count of a timecode like '01:00:00:00' or '01:00:00;00'.

    Returns:
        tuple[int, bool]: Frame count and whether it is drop frame.

    """
    hours, minutes, seconds, frames = (
        int(value) for value in re.split("[:;.]", timecode)
    )
    total = ((hours * 60 + minutes) * 60 + seconds) * rate + frames
    drop_frame = re.search("[;.]", timecode) is not None and rate % 30 == 0
    if drop_frame:
        total_minutes = hours * 60 + minutes
        total -= rate // 15 * (total_minutes - total_minutes // 10)
    return total, drop_frame


def _timecode_text(frame: str, rate: int, drop_frame: bool) -> _Expansion:
    """Timecode of the 'frame' expression, counted like ffmpeg does."""
    if drop_frame:
        drop = rate // 15
        per_10_minutes = rate * 600 - drop * 9
        frame = (
            f"({frame}+{drop * 9}*trunc(({frame})/{per_10_minutes})"
            f"+{drop}*trunc((mod({frame},{per_10_minutes})-{drop})"
            f"/{per_10_minutes // 10}))"
        )
    hours, minutes, seconds, frames = (
        "%{eif:" + expression + ":d:2}"
        for expression in (
            f"trunc(({frame})/{rate * 3600})",
            f"mod(trunc(({frame})/{rate * 60}),60)",
            f"mod(trunc(({frame})/{rate}),60)",
            f"mod({frame},{rate})",
        )
    )
    separator = ";" if drop_frame else ":"
    return _Expansion(f"{hours}:{minutes}:{seconds}{separator}{frames}")


def _get_frame_fields(
    data: dict[str, Any], rate: int, source_timecode: str | None
) -> dict[str, Any]:
    """Values of the keys that change per frame.

    '{current_frame}' counts up from 'frame_start', or shows the frame
    numbers when 'current_frame' is a list of them (renders with frame gaps).
    Timecodes follow the frame number.
    """
    frame_start: int | None = data.get("frame_start")
    frame_start_tc: int | None = data.get("frame_start_tc", frame_start)
    frame_end: int | None = data.get("frame_end", frame_start)
    frame_numbers = data.get("current_frame")
    if isinstance(frame_numbers, list) and frame_numbers:
        first_frame = frame_numbers[0]
        frame_indexes = [str(frame - first_frame) for frame in frame_numbers]
        frame_end = max(frame_numbers)
    else:
        first_frame = frame_start or 0
        frame_indexes = ["n"]
    base_frame = first_frame if frame_start is None else frame_start
    padding = len(str(frame_end))
    if source_timecode:
        source_frame, drop_frame = _timecode_to_frames(source_timecode, rate)

    fields_per_frame = []
    for index in frame_indexes:
        fields: dict[str, Any] = {}
        if frame_start is not None or index != "n":
            fields["current_frame"] = _Expansion(
                f"%{{eif:{index}{first_frame:+d}:d:{padding}}}"
            )
        if frame_start_tc is not None:
            offset = first_frame - base_frame + frame_start_tc
            fields["timecode"] = _timecode_text(
                f"{index}{offset:+d}", rate, False
            )
        if source_timecode:
            fields["source_timecode"] = _timecode_text(
                f"{index}{source_frame:+d}", rate, drop_frame
            )
        fields_per_frame.append(fields)

    if len(fields_per_frame) == 1:
        return fields_per_frame[0]
    return {
        key: [fields[key] for fields in fields_per_frame]
        for key in fields_per_frame[0]
    }


def _get_source_timecode(
    ffprobe_data: dict[str, Any], video_stream: dict[str, Any]
) -> str | None:
    for item in (video_stream, ffprobe_data.get("format") or {}):
        timecode: str | None = item.get("timecode")
        if not timecode:
            timecode = (item.get("tags") or {}).get("timecode")
        # Read like ffmpeg does, it ignores anything after the frames
        match = re.match(r"\d+:\d+:\d+[:;.]\d+", timecode or "")
        if match:
            return match.group(0)
    return None


def _read_sfnt_metrics(
    stream: BinaryIO, start: int, base: int
) -> tuple[int, int, int]:
    """Units per em, ascender and descender of the sfnt font at 'start'.

    FreeType reads them from the 'hhea' table, or from 'OS/2' when both
    are 0.

    Args:
        stream (BinaryIO): Font file.
        start (int): Offset of the font's table directory.
        base (int): Offset the table offsets count from, the start of the
            file in a font collection, of the resource in a '.dfont'.

    """
    stream.seek(start + 4)
    (tables_count,) = struct.unpack(">H", stream.read(2))
    stream.seek(start + 12)
    table_offsets = {}
    for _ in range(tables_count):
        tag, _, offset, _ = struct.unpack(">4sIII", stream.read(16))
        table_offsets[tag] = base + offset
    stream.seek(table_offsets[b"head"] + 18)
    (units_per_em,) = struct.unpack(">H", stream.read(2))
    stream.seek(table_offsets[b"hhea"] + 4)
    ascender, descender = struct.unpack(">hh", stream.read(4))
    if not (ascender or descender) and b"OS/2" in table_offsets:
        stream.seek(table_offsets[b"OS/2"] + 68)
        typo_ascender, typo_descender, _, win_ascent, win_descent = (
            struct.unpack(">hhhHH", stream.read(10))
        )
        if typo_ascender or typo_descender:
            ascender, descender = typo_ascender, typo_descender
        else:
            ascender, descender = win_ascent, -win_descent
    return units_per_em, ascender, descender


def _read_type1_metrics(header: bytes) -> tuple[int, int, int]:
    """Units per em, ascender and descender of a Type 1 font.

    FreeType uses the vertical bounds of '/FontBBox', rounded to whole
    units, and the units per em of '/FontMatrix'.

    Args:
        header (bytes): Clear text part of the font, before 'eexec'.

    """
    numbers = rb"\s*[\[{]\s*([-+\d.eE\s]+?)\s*[\]}]"
    bbox = re.search(rb"/FontBBox" + numbers, header)
    if bbox is None:
        raise ValueError("Type 1 font has no '/FontBBox'.")
    units_per_em = 1000
    matrix = re.search(rb"/FontMatrix" + numbers, header)
    if matrix:
        # 16.16 fixed point, scaled by 1000 like FreeType parses it
        scale = abs(round(float(matrix.group(1).split()[3]) * 65536000))
        if scale and scale != 0x10000:
            units_per_em = (65536000 + scale // 2) // scale
    descender, ascender = (
        # FT_RoundFix
        (fixed + 0x8000 - (fixed < 0)) >> 16
        for fixed in (
            round(float(value) * 65536)
            for value in bbox.group(1).split()[1::2]
        )
    )
    return units_per_em, ascender, descender


def _read_dfont_metrics(stream: BinaryIO) -> tuple[int, int, int]:
    """Metrics of the first 'sfnt' resource of a '.dfont' file."""
    stream.seek(0)
    data_offset, map_offset = struct.unpack(">II", stream.read(8))
    stream.seek(map_offset + 24)
    (type_list_offset,) = struct.unpack(">H", stream.read(2))
    type_list = map_offset + type_list_offset
    stream.seek(type_list)
    (types_count,) = struct.unpack(">H", stream.read(2))
    for _ in range(types_count + 1):
        resource_type, _, refs_offset = struct.unpack(
            ">4sHH", stream.read(8)
        )
        if resource_type != b"sfnt":
            continue
        stream.seek(type_list + refs_offset + 4)
        (resource_offset,) = struct.unpack(">I", stream.read(4))
        # Skip the resource's length
        start = data_offset + (resource_offset & 0xFFFFFF) + 4
        return _read_sfnt_metrics(stream, start, start)
    raise ValueError("Font file has no TrueType or OpenType font.")


def _get_font_metrics(font_path: str, font_size: int) -> tuple[int, int]:
    """Ascent and descent of the font's line in pixels, as FreeType has them.

    Reads TrueType and OpenType fonts and collections, Type 1 fonts
    ('.pfb', '.pfa', '.t1') and '.dfont' files. FreeType scales the
    metrics in 16.16 fixed point and rounds the ascent up and the descent
    down to whole pixels.

    Args:
        font_path (str): Path to the font file.
        font_size (int): Font size in pixels.

    Returns:
        tuple[int, int]: Ascent and descent in pixels.

    """
    with open(font_path, "rb") as stream:
        signature = stream.read(4)
        if signature == b"ttcf":
            # Font collection, ffmpeg uses the first font
            stream.seek(12)
            (font_offset,) = struct.unpack(">I", stream.read(4))
            metrics = _read_sfnt_metrics(stream, font_offset, 0)
        elif signature in (b"\0\1\0\0", b"OTTO", b"true", b"typ1"):
            metrics = _read_sfnt_metrics(stream, 0, 0)
        elif signature[:2] == b"\x80\x01":
            # '.pfb', the clear text is the first segment
            stream.seek(2)
            (length,) = struct.unpack("<I", stream.read(4))
            metrics = _read_type1_metrics(stream.read(length))
        elif signature[:2] == b"%!":
            stream.seek(0)
            metrics = _read_type1_metrics(
                stream.read(65536).split(b"eexec")[0]
            )
        else:
            metrics = _read_dfont_metrics(stream)
    units_per_em, ascender, descender = metrics
    # FT_DivFix and FT_MulFix
    y_scale = (font_size * 64 * 65536 + units_per_em // 2) // units_per_em

    def scale(value: int) -> int:
        scaled = (abs(value) * y_scale + 0x8000) >> 16
        return scaled if value >= 0 else -scaled

    return -(-scale(ascender) // 64), -(scale(descender) // 64)


def _get_metadata_args(source_ffmpeg_cmd: str | None) -> list[str]:
    """Metadata arguments of the command that created the input."""
    if not source_ffmpeg_cmd:
        return []
    args = source_ffmpeg_cmd.split(" ")
    output = []
    for arg, value in zip(args, args[1:]):
        if arg in ("-metadata", "-metadata:s:v:0"):
            output.extend([arg, value])
    return output


def burnins_from_data(
    input_path: str,
    output_path: str,
    data: dict[str, Any],
    *,
    burnin_values: dict[str, str],
    options: dict[str, Any] | None = None,
    full_input_path: str | None = None,
    first_frame: int | None = None,
    source_ffmpeg_cmd: str | None = None,
    logger: logging.Logger | None = None,
) -> None:
    """Render the input with burnins to the output.

    Templates are filled like 'str.format' with 'data'. A key missing in the
    data is drawn as 'N/A', an optional part ('<...>') with a missing key is
    left out. A list value has a value per frame.

    Keys filled by this function:
        current_frame: Frame number counted from 'frame_start'. When
            'current_frame' in 'data' is a list, its frame numbers.
        timecode: Timecode of the frame, starting at 'frame_start_tc'
            (default 'frame_start').
        source_timecode: Timecode of the frame from the input's timecode.
        resolution_width, resolution_height, fps: Of the input, when not
            in 'data'.

    Args:
        input_path (str): Input movie, or image sequence pattern like
            'name.%04d.png' with 'first_frame'.
        output_path (str): Output path, with the input's extension.
        data (dict[str, Any]): Data to fill the templates.
        burnin_values (dict[str, str]): Template per position, e.g.
            '{"bottom_right": "{current_frame}"}'.
        options (Optional[dict[str, Any]]): Look of the burnins, see
            'DEFAULT_OPTIONS'. 'font' is a path to a font file (default
            Liberation Sans), 'fps' is the timecode frame rate (default the
            input's) and the frame rate of an image sequence input.
        full_input_path (Optional[str]): File to probe, the first file of
            an image sequence.
        first_frame (Optional[int]): First frame of an image sequence
            input and output.
        source_ffmpeg_cmd (Optional[str]): Command that created the input,
            its codec and metadata arguments are used for the output.
        logger (Optional[logging.Logger]): Logger.

    """
    log = logger or Logger.get_logger(__name__)
    options = {**DEFAULT_OPTIONS, **(options or {})}

    templates = {
        position.strip().lower(): str(template)
        for position, template in burnin_values.items()
        if template
    }
    unknown_positions = set(templates) - set(POSITIONS)
    if unknown_positions:
        raise ValueError(
            f"Unknown burnin positions: {', '.join(sorted(unknown_positions))}"
        )

    ffprobe_data = get_ffprobe_data(full_input_path or input_path, log)
    streams = ffprobe_data.get("streams") or []
    video_stream = next(
        (stream for stream in streams if stream.get("codec_type") == "video"),
        None,
    )
    if video_stream is None:
        raise ValueError(f"Input '{input_path}' has no video stream.")

    r_frame_rate = video_stream.get("r_frame_rate") or "0/0"
    fps = options.get("fps")
    is_sequence = first_frame is not None
    if is_sequence and fps:
        input_rate = float(fps)
    else:
        input_rate = convert_ffprobe_fps_to_float(r_frame_rate)
    # ffmpeg starts the earliest stream at 0
    start_offset = float(video_stream.get("start_time") or 0) - float(
        (ffprobe_data.get("format") or {}).get("start_time") or 0
    )

    fill_data = {
        "resolution_width": video_stream.get("width", MISSING_KEY_VALUE),
        "resolution_height": video_stream.get("height", MISSING_KEY_VALUE),
        "fps": convert_ffprobe_fps_value(r_frame_rate),
        **data,
        **_get_frame_fields(
            data,
            round(float(fps) if fps else input_rate),
            _get_source_timecode(ffprobe_data, video_stream),
        ),
    }

    font_path = options.get("font") or get_liberation_font_path()
    font_size = options["font_size"]
    padding = options["bg_padding"]
    ascent, descent = _get_font_metrics(font_path, font_size)
    # The box is as high as the font's line, its ascent and descent count
    #   as padding
    padding_top = max(padding - ascent, 0)
    padding_bottom = max(padding - descent, 0)
    x_margin = options["x_offset"] + padding
    top_y = options["y_offset"] + padding_top
    drawtext_options = {
        "fontfile": font_path,
        "fontsize": str(font_size),
        "fontcolor": f"{options['font_color']}@{options['opacity']}",
        "y_align": "font",
    }
    if options.get("bg_color") is not None:
        drawtext_options.update({
            "box": "1",
            "boxcolor": f"{options['bg_color']}@{options['bg_opacity']}",
            "boxborderw": (
                f"{padding_top}|{padding}|{padding_bottom}|{padding}"
            ),
        })

    filters = []
    commands = []
    for position in POSITIONS:
        template = templates.get(position)
        if not template:
            continue
        template = StringTemplate(template).remove_optional_parts_for_data(
            fill_data
        )
        texts = _fill_template(template, fill_data)
        if not any(texts):
            continue

        if position.endswith("left"):
            x = str(x_margin)
        elif position.endswith("right"):
            # Keep the left edge in place when the text gets narrower (e.g.
            #   kerned '11' in frame numbers), move it only for wider text.
            #   A 'text' command parses the expression again, which clears
            #   the stored edge.
            x = (
                f"st(0,if(ld(0),min(ld(0),w-tw-{x_margin}),w-tw-{x_margin}))"
            )
        else:
            x = "(w-tw)/2"
        # 'th' is the height of the box, the font's line height
        y = (
            str(top_y) if position.startswith("top")
            else f"h-th-{options['y_offset'] + padding_bottom}"
        )
        label = f"drawtext@{position}"
        filters.append(_filter(
            label, {**drawtext_options, "x": x, "y": y, "text": texts[0]}
        ))
        for frame_index in range(1, len(texts)):
            text = texts[frame_index]
            if text != texts[frame_index - 1]:
                # Halfway before the frame, so rounded frame timestamps
                #   still hit it
                seconds = start_offset + (frame_index - 0.5) / input_rate
                commands.append(f"{seconds:.6f} {label} text {_quote(text)};")

    args = get_ffmpeg_tool_args("ffmpeg", "-hide_banner", "-nostats", "-y")
    if is_sequence:
        if fps:
            args.extend(["-framerate", str(fps)])
        args.extend(["-start_number", str(first_frame)])
    args.extend(["-i", input_path])
    args.extend(get_ffmpeg_format_args(ffprobe_data, source_ffmpeg_cmd))
    args.extend(
        get_ffmpeg_codec_args(ffprobe_data, source_ffmpeg_cmd, logger=log)
    )
    args.extend(_get_metadata_args(source_ffmpeg_cmd))
    if any(stream.get("codec_type") == "audio" for stream in streams):
        # Only the picture changes, keep the audio as it is
        args.extend(["-codec:a", "copy"])
    if is_sequence:
        args.extend(["-start_number", str(first_frame)])

    commands_path = None
    if commands:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            newline="\n",
            prefix="ayon_burnin_",
            suffix=".txt",
            delete=False,
        ) as stream:
            stream.write("\n".join(commands))
            commands_path = stream.name
        filters.insert(0, _filter("sendcmd", {"f": commands_path}))
    if filters:
        args.extend(["-filter:v", ",".join(filters)])
    args.append(output_path)

    log.debug("Burnin command: %s", args)
    try:
        run_subprocess(args, logger=log)
    finally:
        if commands_path:
            os.remove(commands_path)

    first_output = output_path % first_frame if is_sequence else output_path
    if not os.path.exists(first_output):
        raise RuntimeError(f"Burnin output was not written: {first_output}")
