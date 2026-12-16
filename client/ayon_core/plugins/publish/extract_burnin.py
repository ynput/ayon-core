"""Extract review media with burnins.

Burnins are drawn with ffmpeg 'drawtext'. Each position draws a template
filled with publish data. Values that change per frame are drawn by ffmpeg:
the frame number and timecodes with expressions on the frame index, lists of
values (e.g. an animated focal length) with 'sendcmd' commands.
"""
from __future__ import annotations

import copy
import json
import logging
import os
import platform
import re
import shutil
import string
import struct
import tempfile
from collections.abc import Mapping, Sequence
from typing import Any, BinaryIO

import pyblish.api

from ayon_core import resources
from ayon_core.lib import (
    Logger,
    StringTemplate,
    convert_ffprobe_fps_to_float,
    convert_ffprobe_fps_value,
    convert_input_paths_for_ffmpeg,
    get_ffmpeg_codec_args,
    get_ffmpeg_format_args,
    get_ffmpeg_tool_args,
    get_ffprobe_data,
    run_subprocess,
    should_convert_for_ffmpeg,
)
from ayon_core.lib.profiles_filtering import filter_profiles
from ayon_core.pipeline import (
    publish,
    get_temp_dir
)
from ayon_core.pipeline.publish.lib import (
    add_repre_files_for_cleanup,
    get_default_reviewable_layers,
    get_file_collections,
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


class ExtractBurnin(publish.Extractor):
    """
    Extractor to create video with pre-defined burnins from
    existing extracted video representation.

    It will work only on representations having `burnin = True` or
    `tags` including `burnin`
    """

    label = "Extract burnins"
    order = pyblish.api.ExtractorOrder + 0.03

    families = ["review", "burnin"]
    settings_category = "core"

    optional = True

    positions = [
        "top_left", "top_centered", "top_right",
        "bottom_right", "bottom_centered", "bottom_left"
    ]
    # Default options for burnins for cases that are not set in presets.
    default_options = {
        "font_size": 42,
        "font_color": [255, 255, 255, 1.0],
        "bg_color": [0, 0, 0, 0.5],
        "bg_padding": 5,
        "x_offset": 5,
        "y_offset": 5
    }

    # Configurable by Settings
    profiles = None
    options = None

    def process(self, instance):
        if not self.profiles:
            self.log.warning("No profiles present for create burnin")
            return

        if not instance.data.get("representations"):
            self.log.debug(
                "Instance does not have filled representations. Skipping")
            return

        self.main_process(instance)

        # Remove only representation tagged with both
        # tags `delete` and `burnin`
        for repre in tuple(instance.data["representations"]):
            if all(x in repre.get("tags", []) for x in ['delete', 'burnin']):
                self.log.debug("Removing representation: {}".format(repre))
                instance.data["representations"].remove(repre)

    def _get_burnins_per_representations(self, instance, src_burnin_defs):
        """

        Args:
            instance (pyblish.api.Instance): Pyblish instance.
            src_burnin_defs (list): Burnin definitions.

        Returns:
            list[tuple[dict, list]]: List of tuples containing representation
                and its burnin definitions.

        """
        self.log.debug(
            "Filtering of representations and their burnins starts"
        )

        filtered_repres = []
        repres = instance.data.get("representations") or []
        for idx, repre in enumerate(repres):
            self.log.debug("repre ({}): `{}`".format(idx + 1, repre["name"]))
            if not self.repres_is_valid(repre):
                continue

            repre_burnin_links = repre.get("burnins", [])
            self.log.debug(
                "repre_burnin_links: {}".format(repre_burnin_links)
            )

            burnin_defs = copy.deepcopy(src_burnin_defs)

            # Filter output definition by `burnin` representation key
            repre_linked_burnins = [
                burnin_def
                for burnin_def in burnin_defs
                if burnin_def["name"] in repre_burnin_links
            ]
            self.log.debug(
                "repre_linked_burnins: {}".format(repre_linked_burnins)
            )

            # if any match then replace burnin defs and follow tag filtering
            if repre_linked_burnins:
                burnin_defs = repre_linked_burnins

            # Filter output definition by representation tags (optional)
            repre_burnin_defs = self.filter_burnins_by_tags(
                burnin_defs, repre["tags"]
            )
            if not repre_burnin_defs:
                self.log.debug(
                    "Skipped representation. All burnin definitions from"
                    " selected profile do not match to representation's"
                    " tags. \"{}\"".format(repre["tags"])
                )
                continue
            filtered_repres.append((repre, repre_burnin_defs))

        return filtered_repres

    def main_process(self, instance):
        host_name = instance.context.data["hostName"]
        product_base_type = instance.data.get("productBaseType")
        if not product_base_type:
            product_base_type = instance.data["productType"]
        product_name = instance.data["productName"]
        task_data = instance.data["anatomyData"].get("task", {})
        task_name = task_data.get("name")
        task_type = task_data.get("type")

        filtering_criteria = {
            "host_names": host_name,
            "product_base_types": product_base_type,
            "product_names": product_name,
            "task_names": task_name,
            "task_types": task_type,
        }
        profile = filter_profiles(
            self.profiles,
            filtering_criteria,
            logger=self.log
        )
        if not profile:
            self.log.debug(
                "Skipped instance. None of profiles in presets are for"
                f" Host name: \"{host_name}\""
                f" | Product base type: \"{product_base_type}\""
                f" | Product name \"{product_name}\""
                f" | Task name \"{task_name}\""
                f" | Task type \"{task_type}\""
            )
            return

        # Pre-filter burnin definitions by instance families
        burnin_defs = self.filter_burnins_defs(profile, instance)
        if not burnin_defs:
            self.log.debug(
                "Skipped instance. Burnin definitions are not set for profile"
                f" Host name: \"{host_name}\""
                f" | Product base type: \"{product_base_type}\""
                f" | Task name \"{task_name}\""
                f" | Profile \"{profile}\""
            )
            return

        burnins_per_repres = self._get_burnins_per_representations(
            instance, burnin_defs
        )
        if not burnins_per_repres:
            self.log.debug(
                "Skipped instance. No representations found matching a burnin"
                " definition in: %s", burnin_defs
            )
            return

        burnin_options = self._get_burnin_options()

        # Prepare basic data for processing
        _burnin_data, _temp_data = self.prepare_basic_data(instance)

        anatomy = instance.context.data["anatomy"]
        project_settings = instance.context.data["project_settings"]
        review_layers = get_default_reviewable_layers(project_settings)

        for repre, repre_burnin_defs in burnins_per_repres:
            # Create copy of `_burnin_data` and `_temp_data` for repre.
            burnin_data = copy.deepcopy(_burnin_data)
            temp_data = copy.deepcopy(_temp_data)

            # Prepare representation based data.
            self.prepare_repre_data(instance, repre, burnin_data, temp_data)

            src_repre_staging_dir = repre["stagingDir"]
            # Should convert representation source files before processing?
            repre_files = repre["files"]
            if isinstance(repre_files, (tuple, list)):
                filename = repre_files[0]
                src_filepaths = [
                    os.path.join(src_repre_staging_dir, filename)
                    for filename in repre_files
                ]
            else:
                filename = repre_files
                src_filepaths = [os.path.join(src_repre_staging_dir, filename)]

            first_input_path = os.path.join(src_repre_staging_dir, filename)
            # Determine if representation requires pre conversion for ffmpeg
            do_convert = should_convert_for_ffmpeg(
                first_input_path, review_layers=review_layers
            )
            # If result is None the requirement of conversion can't be
            #   determined
            if do_convert is None:
                self.log.debug(
                    "Can't determine if representation requires conversion."
                    " Skipped."
                )
                continue

            # Do conversion if needed
            #   - change staging dir of source representation
            #   - must be set back after output definitions processing
            if do_convert:
                new_staging_dir = get_temp_dir(
                    project_name=instance.context.data["projectName"],
                    use_local_temp=True,
                )
                repre["stagingDir"] = new_staging_dir

                convert_input_paths_for_ffmpeg(
                    src_filepaths,
                    new_staging_dir,
                    review_layers=review_layers,
                    logger=self.log,
                )

            # Add anatomy keys to burnin_data.
            filled_anatomy = anatomy.format_all(burnin_data)
            burnin_data["anatomy"] = filled_anatomy.get_solved()

            custom_data = copy.deepcopy(
                instance.data.get("customData") or {}
            )

            # Add context data burnin_data.
            burnin_data["custom"] = custom_data

            # Add data members.
            burnin_data.update(instance.data.get("burninDataMembers", {}))

            # Add source camera name to burnin data
            camera_name = repre.get("camera_name")
            if camera_name:
                burnin_data["camera_name"] = camera_name

            first_output = True

            files_to_delete = []

            repre_burnin_options = copy.deepcopy(burnin_options)
            # Use fps from representation for output in options
            fps = repre.get("fps")
            if fps is not None:
                repre_burnin_options["fps"] = fps
                # TODO Should we use fps from source representation to fill
                #  it in review?
                # burnin_data["fps"] = fps

            for burnin_def in repre_burnin_defs:
                filename_suffix = burnin_def["name"]
                new_repre = copy.deepcopy(repre)
                new_repre["stagingDir"] = src_repre_staging_dir

                # Keep "ftrackreview" tag only on first output
                if first_output:
                    first_output = False
                elif "ftrackreview" in new_repre["tags"]:
                    new_repre["tags"].remove("ftrackreview")

                burnin_values = {}
                for key in self.positions:
                    value = burnin_def.get(key)
                    if value:
                        burnin_values[key] = value

                # Remove "delete" tag from new representation
                if "delete" in new_repre["tags"]:
                    new_repre["tags"].remove("delete")

                if len(repre_burnin_defs) > 1:
                    # Update name and outputName to be
                    # able have multiple outputs in case of more burnin presets
                    # Join previous "outputName" with filename suffix
                    new_name = "_".join(
                        [new_repre["outputName"], filename_suffix]
                    )
                    new_repre["name"] = new_name
                    new_repre["outputName"] = new_name

                # Prepare paths and files for process.
                self.input_output_paths(
                    repre, new_repre, temp_data, filename_suffix
                )

                self.log.debug(
                    "Burnin values: %s", json.dumps(burnin_values, indent=4)
                )
                burnins_from_data(
                    temp_data["full_input_path"],
                    temp_data["full_output_path"],
                    burnin_data,
                    burnin_values=burnin_values,
                    options=repre_burnin_options,
                    full_input_path=temp_data["full_input_paths"][0],
                    first_frame=temp_data["first_frame"],
                    source_ffmpeg_cmd=new_repre.get("ffmpeg_cmd"),
                    logger=self.log,
                )

                for filepath in temp_data["full_input_paths"]:
                    filepath = filepath.replace("\\", "/")
                    if filepath not in files_to_delete:
                        files_to_delete.append(filepath)

                # Add new representation to instance
                instance.data["representations"].append(new_repre)

                add_repre_files_for_cleanup(instance, new_repre)

            # Cleanup temp staging dir after processing of output definitions
            if do_convert:
                temp_dir = repre["stagingDir"]
                shutil.rmtree(temp_dir)
                # Set staging dir of source representation back to previous
                #   value
                repre["stagingDir"] = src_repre_staging_dir

            # Remove source representation
            # NOTE we maybe can keep source representation if necessary
            instance.data["representations"].remove(repre)

            self.log.debug("Files to delete: {}".format(files_to_delete))

            # Delete input files
            for filepath in files_to_delete:
                if os.path.exists(filepath):
                    os.remove(filepath)
                    self.log.debug("Removed: \"{}\"".format(filepath))

    def _get_burnin_options(self):
        """Get the burnin options from `ExtractBurnin` settings.

        Returns:
            dict[str, Any]: Burnin options.

        """
        # Prepare burnin options
        burnin_options = copy.deepcopy(self.default_options)
        if self.options:
            for key, value in self.options.items():
                if value is not None:
                    burnin_options[key] = copy.deepcopy(value)

        # Convert colors defined as list of numbers RGBA (0-255)
        # BG Color
        bg_color = burnin_options.get("bg_color")
        if bg_color and isinstance(bg_color, list):
            bg_red, bg_green, bg_blue, bg_alpha = bg_color
            bg_color_hex = "#{0:0>2X}{1:0>2X}{2:0>2X}".format(
                bg_red, bg_green, bg_blue
            )
            burnin_options["bg_opacity"] = bg_alpha
            burnin_options["bg_color"] = bg_color_hex

        # FG Color
        font_color = burnin_options.get("font_color")
        if font_color and isinstance(font_color, list):
            fg_red, fg_green, fg_blue, fg_alpha = font_color
            fg_color_hex = "#{0:0>2X}{1:0>2X}{2:0>2X}".format(
                fg_red, fg_green, fg_blue
            )
            burnin_options["opacity"] = fg_alpha
            burnin_options["font_color"] = fg_color_hex

        # Define font filepath
        # - font filepath may be defined in settings
        font_filepath = burnin_options.get("font_filepath")
        if font_filepath and isinstance(font_filepath, dict):
            sys_name = platform.system().lower()
            font_filepath = font_filepath.get(sys_name)

        if font_filepath and isinstance(font_filepath, str):
            font_filepath = font_filepath.format_map(os.environ)
            if not os.path.exists(font_filepath):
                font_filepath = None

        # Use default AYON font
        if not font_filepath:
            font_filepath = resources.get_liberation_font_path()

        burnin_options["font"] = font_filepath

        return burnin_options

    def prepare_basic_data(self, instance):
        """Pick data from instance for processing and for burnin strings.

        Args:
            instance (Instance): Currently processed instance.

        Returns:
            tuple: `(burnin_data, temp_data)` - `burnin_data` contain data for
                filling burnin strings. `temp_data` are for repre pre-process
                preparation.
        """
        self.log.debug("Preparing basic data for burnins")
        context = instance.context

        version = instance.data.get("version")
        if version is None:
            version = context.data.get("version")

        frame_start = instance.data.get("frameStart")
        if frame_start is None:
            self.log.warning(
                "Key \"frameStart\" is not set. Setting to \"0\"."
            )
            frame_start = 0
        frame_start = int(frame_start)

        frame_end = instance.data.get("frameEnd")
        if frame_end is None:
            self.log.warning(
                "Key \"frameEnd\" is not set. Setting to \"1\"."
            )
            frame_end = 1
        frame_end = int(frame_end)

        handle_start = instance.data.get("handleStart")
        if handle_start is None:
            handle_start = context.data.get("handleStart") or 0

        handle_end = instance.data.get("handleEnd")
        if handle_end is None:
            handle_end = context.data.get("handleEnd") or 0

        frame_start_handle = frame_start - int(handle_start)
        frame_end_handle = frame_end + int(handle_end)

        burnin_data = copy.deepcopy(instance.data["anatomyData"])

        if "slate.farm" in instance.data["families"]:
            frame_start_handle += 1

        burnin_data["version"] = int(version)
        comment = instance.data["comment"]
        if comment:
            burnin_data["comment"] = comment

        temp_data = {
            "frame_start": frame_start,
            "frame_end": frame_end,
            "frame_start_handle": frame_start_handle,
            "frame_end_handle": frame_end_handle
        }

        self.log.debug(
            "Basic burnin_data: {}".format(json.dumps(burnin_data, indent=4))
        )

        return burnin_data, temp_data

    def repres_is_valid(self, repre):
        """Validation if representation should be processed.

        Args:
            repre (dict): Representation which should be checked.

        Returns:
            bool: False if can't be processed else True.
        """

        if "burnin" not in (repre.get("tags") or []):
            self.log.debug((
                "Representation \"{}\" does not have \"burnin\" tag. Skipped."
            ).format(repre["name"]))
            return False

        if not repre.get("files"):
            self.log.warning((
                "Representation \"{}\" have empty files. Skipped."
            ).format(repre["name"]))
            return False
        return True

    def filter_burnins_by_tags(self, burnin_defs, tags):
        """Filter burnin definitions by entered representation tags.

        Burnin definitions without tags filter are marked as valid.

        Args:
            burnin_defs (list): Burnin definitions.
            tags (list): Tags of processed representation.

        Returns:
            list: Contain all burnin definitions matching entered tags.

        """
        filtered_burnins = []
        repre_tags_low = set(tag.lower() for tag in tags)
        for burnin_def in burnin_defs:
            valid = True
            tag_filters = burnin_def["filter"]["tags"]
            if tag_filters:
                # Check tag filters
                tag_filters_low = set(tag.lower() for tag in tag_filters)

                valid = bool(repre_tags_low & tag_filters_low)

            if valid:
                filtered_burnins.append(burnin_def)
        return filtered_burnins

    def input_output_paths(
        self, src_repre, new_repre, temp_data, filename_suffix
    ):
        """Prepare input and output paths for representation.

        Store data to `temp_data` for keys "full_input_path" which is full path
        to source files optionally with sequence formatting,
        "full_output_path" full path to output with optionally with sequence
        formatting, "full_input_paths" list of all source files which will be
        deleted when burnin script ends, "repre_files" list of output
        filenames.

        Args:
            new_repre (dict): Currently processed new representation.
            temp_data (dict): Temp data of representation process.
            filename_suffix (str): Filename suffix added to inputl filename.

        Returns:
            None: This is processing method.
        """
        # TODO we should find better way to know if input is sequence
        input_filenames = new_repre["files"]
        is_sequence = False
        if isinstance(input_filenames, (tuple, list)):
            if len(input_filenames) > 1:
                is_sequence = True

        # Sequence must have defined first frame
        # - not used if input is not a sequence
        first_frame = None
        if is_sequence:
            collections, _ = get_file_collections(input_filenames)
            if not collections:
                is_sequence = False
            else:
                input_filename = new_repre["sequence_file"]
                collection = collections[0]
                indexes = list(collection.indexes)
                padding = len(str(max(indexes)))
                head = collection.format("{head}")
                tail = collection.format("{tail}")
                output_filename = "{}%{:0>2}d{}{}".format(
                    head, padding, filename_suffix, tail
                )
                repre_files = []
                for idx in indexes:
                    repre_files.append(output_filename % idx)

                first_frame = min(indexes)

        if not is_sequence:
            input_filename = input_filenames
            if isinstance(input_filename, (tuple, list)):
                input_filename = input_filename[0]

            filepart_start, ext = os.path.splitext(input_filename)
            dir_path, basename = os.path.split(filepart_start)
            output_filename = basename + filename_suffix + ext
            if dir_path:
                output_filename = os.path.join(dir_path, output_filename)

            repre_files = output_filename

        src_stagingdir = src_repre["stagingDir"]
        dst_stagingdir = new_repre["stagingDir"]
        full_input_path = os.path.join(
            os.path.normpath(src_stagingdir), input_filename
        ).replace("\\", "/")
        full_output_path = os.path.join(
            os.path.normpath(dst_stagingdir), output_filename
        ).replace("\\", "/")

        temp_data["full_input_path"] = full_input_path
        temp_data["full_output_path"] = full_output_path
        temp_data["first_frame"] = first_frame

        new_repre["files"] = repre_files

        self.log.debug("full_input_path: {}".format(full_input_path))
        self.log.debug("full_output_path: {}".format(full_output_path))

        # Prepare full paths to input files and filenames for reprensetation
        full_input_paths = []
        if is_sequence:
            for filename in input_filenames:
                filepath = os.path.join(
                    os.path.normpath(src_stagingdir), filename
                ).replace("\\", "/")
                full_input_paths.append(filepath)

        else:
            full_input_paths.append(full_input_path)

        temp_data["full_input_paths"] = full_input_paths

    def prepare_repre_data(self, instance, repre, burnin_data, temp_data):
        """Prepare data for representation.

        Args:
            instance (pyblish.api.Instance): Currently processed Instance.
            repre (dict): Currently processed representation.
            burnin_data (dict): Copy of basic burnin data based on instance
                data.
            temp_data (dict): Copy of basic temp data
        """
        # Add representation name to burnin data
        burnin_data["representation"] = repre["name"]

        # no handles switch from profile tags
        if "no-handles" in repre["tags"]:
            burnin_frame_start = temp_data["frame_start"]
            burnin_frame_end = temp_data["frame_end"]

        else:
            burnin_frame_start = temp_data["frame_start_handle"]
            burnin_frame_end = temp_data["frame_end_handle"]

        burnin_duration = burnin_frame_end - burnin_frame_start + 1

        burnin_data.update({
            "frame_start": burnin_frame_start,
            "frame_end": burnin_frame_end,
            "duration": burnin_duration,
        })
        temp_data["duration"] = burnin_duration

        repre_frames = repre.get("frames")
        if repre_frames:
            burnin_data["current_frame"] = list(repre_frames)

        # Add values for slate frames
        burnin_slate_frame_start = burnin_frame_start

        # Move frame start by 1 frame when slate is used.
        if (
            "slate" in instance.data["families"]
            and "slate-frame" in repre["tags"]
        ):
            burnin_slate_frame_start -= 1

        self.log.debug("burnin_slate_frame_start: {}".format(
            burnin_slate_frame_start
        ))

        burnin_data.update({
            "slate_frame_start": burnin_slate_frame_start,
            "slate_frame_end": burnin_frame_end,
            "slate_duration": (
                burnin_frame_end - burnin_slate_frame_start + 1
            )
        })

        # burnin source resolution which might be different than on review
        repre_source_resolution_width = repre.get("source_resolution_width")
        repre_source_resolution_height = repre.get("source_resolution_height")
        if repre_source_resolution_width and repre_source_resolution_height:
            burnin_data.update({
                "source_resolution_width": repre_source_resolution_width,
                "source_resolution_height": repre_source_resolution_height
            })

    def filter_burnins_defs(self, profile, instance):
        """Filter outputs by their values from settings.

        Output definitions with at least one value are marked as valid.

        Args:
            profile (dict): Profile from presets matching current context.
            instance (pyblish.api.Instance): Publish instance.

        Returns:
            list[dict[str, Any]]: Contain all valid output definitions.

        """
        filtered_burnin_defs = []

        burnin_defs = profile.get("burnins")
        if not burnin_defs:
            return filtered_burnin_defs

        families = self.families_from_instance(instance)

        for orig_burnin_def in burnin_defs:
            burnin_def = copy.deepcopy(orig_burnin_def)
            filename_suffix = burnin_def["name"]

            def_filter = burnin_def["filter"]
            families_filters = def_filter["families"]
            if not self.families_filter_validation(
                families, families_filters
            ):
                self.log.debug(
                    f"Skipped burnin definition \"{filename_suffix}\"."
                    f" Family filters ({families_filters}) does not match"
                    f" current instance families: {families}"
                )
                continue

            # Burnin values
            new_burnin_def = {}
            burnin_values = {}
            for key, value in tuple(burnin_def.items()):
                key_low = key.lower()
                if key_low not in self.positions:
                    new_burnin_def[key] = value
                elif value:
                    burnin_values[key_low] = value

            # Skip processing if burnin values are not set
            if not burnin_values:
                self.log.warning((
                    "Burnin values for Burnin definition \"{}\""
                    " are not filled. Definition will be skipped."
                    " Origin value: {}"
                ).format(filename_suffix, str(orig_burnin_def)))
                continue

            new_burnin_def.update(burnin_values)

            filtered_burnin_defs.append(new_burnin_def)

            self.log.debug((
                "Burnin definition \"{}\" passed first filtering."
            ).format(filename_suffix))

        return filtered_burnin_defs

    def families_filter_validation(self, families, output_families_filter):
        """Determines if entered families intersect with families filters.

        All family values are lowered to avoid unexpected results.
        """

        families_filter_lower = set(family.lower() for family in
                                    output_families_filter
                                    # Exclude empty filter values
                                    if family)
        if not families_filter_lower:
            return True
        return any(family.lower() in families_filter_lower
                   for family in families)

    def families_from_instance(self, instance):
        """Return all families of entered instance."""
        families = []
        family = instance.data.get("family")
        if family:
            families.append(family)

        for family in (instance.data.get("families") or tuple()):
            if family not in families:
                families.append(family)
        return families
