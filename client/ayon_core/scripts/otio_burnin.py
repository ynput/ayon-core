from __future__ import annotations

import math
import os
import string
import sys
import subprocess
import platform
import json
import tempfile
from string import Formatter

try:
    from otio_burnins_adapter import ffmpeg_burnins
except ImportError:
    import opentimelineio_contrib.adapters.ffmpeg_burnins as ffmpeg_burnins

try:
    from fontTools.ttLib import TTFont
except ImportError:
    TTFont = None

from PIL import ImageFont

from ayon_core.lib import (
    get_ffmpeg_tool_args,
    get_ffmpeg_codec_args,
    get_ffmpeg_format_args,
    convert_ffprobe_fps_value,
    is_ffmpeg_option_supported,
    StringTemplate,
)

FFMPEG_EXE_ARGS = get_ffmpeg_tool_args("ffmpeg")
FFMPEG_EXE_COMMAND = subprocess.list2cmdline(FFMPEG_EXE_ARGS)
FFMPEG = (
    '{}%(input_args)s -i "%(input)s" %(filters)s %(args)s%(output)s'
).format(FFMPEG_EXE_COMMAND)

DRAWTEXT = "drawtext@%(label)s=%(args)s"
TIMECODE = (
    "drawtext=timecode=\\'%(timecode)s\\':timecode_rate=%(fps).02f:%(args)s"
)

MISSING_KEY_VALUE = "N/A"
CURRENT_FRAME_KEY = "{current_frame}"
CURRENT_FRAME_SPLITTER = "_-_CURRENT_FRAME_-_"
TIMECODE_KEY = "{timecode}"
SOURCE_TIMECODE_KEY = "{source_timecode}"


def _get_text_width_fonttools(
    text: str, font_path: str, font_size: int
) -> int | None:
    if TTFont is None:
        return None

    # Ignore if file cannot be read by TTF
    try:
        font = TTFont(font_path)
    except Exception:
        return None

    # Get Units Per Em (usually 2048 or 1000)
    units_per_em = font["head"].unitsPerEm

    # Get the horizontal metrics table
    hmtx = font["hmtx"]

    # Get the character map to map characters to glyph names
    cmap = font.getBestCmap()

    total_advance = 0
    for char in text:
        # Get glyph name for the character
        glyph_name = cmap.get(ord(char))
        if glyph_name:
            # Get advance width in font units
            advance_width, left_side_bearing = hmtx[glyph_name]
            total_advance += advance_width

    # Scale from font units to pixels: (units * size) / unitsPerEm
    width_px = (total_advance * font_size) / units_per_em

    # FFmpeg usually applies ceil() to the final result
    return math.ceil(width_px)


def _get_text_width_ffmpeg(
    text: str,
    font_file: str,
    font_size: int,
):
    text = (
        text
        .replace("\\", "\\\\")
        .replace(",", "\\,")
        .replace(":", "\\:")
    )
    font_file = (
        font_file
        .replace("\\", "\\\\")
        .replace(",", "\\,")
        .replace(":", "\\:")
    )
    draw_text_filter = (
        f"drawtext=text='{text}':fontfile='{font_file}':fontsize={font_size}"
        f":x=0+0*print(tw\\,8):y=0"
    )
    args = list(FFMPEG_EXE_ARGS)
    args.extend([
        "-hide_banner", "-loglevel", "fatal",
        "-f", "lavfi", "-i", "color=c=blue:s=1920x1080",
        "-vf", draw_text_filter,
        "-frames:v", "1",
        "-f", "null", "-",
    ])
    process = subprocess.run(
        args,
        stderr=subprocess.PIPE,
    )
    if process.returncode != 0:
        return None
    text_width = None
    for line in process.stderr.splitlines():
        try:
            line = float(line.decode("utf-8"))
            width = math.ceil(line)
            if text_width is None:
                text_width = width
            elif width > text_width:
                text_width = width

        except ValueError:
            pass
    return text_width


def get_text_width(text: str, font_path: str, font_size: int) -> int:
    width = _get_text_width_fonttools(text, font_path, font_size)
    if width is not None:
        return width
    width = _get_text_width_ffmpeg(text, font_path, font_size)
    if width is not None:
        return width

    font = ImageFont.truetype(font_path, font_size)
    return math.ceil(font.getlength(text))


def get_metrics(font: ImageFont.FreeTypeFont) -> tuple[float, float]:
    """Return a ascent, descent for a font in pixels.

    Pillow's `font.getmetrics()` can under-report extremes for some fonts.
    To avoid clipping when aligning text, we additionally measure a broad set
    of printable characters via `font.getbbox(..., anchor="ms")` and clamp the
    returned metrics to those observed bounds.

    Returns:
        tuple[float, float]: A 2-tuple of `(ascent, descent)` where both values
            are positive pixel distances above and below the baseline,
            respectively, rounded up to whole pixels.

    """
    # official metrics
    ascent, descent = font.getmetrics()

    # measured real metrics
    _, top, _, bottom = font.getbbox(string.printable, anchor="ms")

    ascent = max(ascent, abs(math.ceil(top)))
    descent = max(descent, abs(math.ceil(bottom)))
    return ascent, descent


def get_drawtext_kwargs(align, resolution, text: str, options: dict):
    """Returns a dictionary of arguments for the drawtext filter."""

    font_file = options["font"]
    font_size = options["font_size"]

    font = ImageFont.truetype(font_file, font_size)
    ascent, descent = get_metrics(font)
    ffmpeg_font_file = (
        font_file
        .replace("\\", "\\\\")
        .replace(",", "\\,")
        .replace(":", "\\:")
    )
    args = {
        "fontfile": f"'{ffmpeg_font_file}'",
        "fontsize": font_size,
        "fontcolor": f"{options['font_color']}@{options['opacity']:.1f}",
        "y_align": "font",
    }

    # padding
    pad_l = pad_r = pad_t = pad_b = 0
    if padding := options.get("bg_padding"):
        # distance from the top of an uppercase A to the ascend
        pad_t = max(padding - ascent, 0)
        pad_b = max(padding - descent, 0)
        pad_l = pad_r = padding

    # border box
    if options.get("bg_color") is not None:
        args["box"] = "1"
        args["boxcolor"] = f"{options['bg_color']}@{options['bg_opacity']}"
        args["boxborderw"] = f"{pad_t}|{pad_r}|{pad_b}|{pad_l}"

    # x position
    x_pos = 0
    if align in (ffmpeg_burnins.TOP_CENTERED, ffmpeg_burnins.BOTTOM_CENTERED):
        x_pos = "w/2-tw/2"

    elif align in (ffmpeg_burnins.TOP_RIGHT, ffmpeg_burnins.BOTTOM_RIGHT):
        text_width = get_text_width(text, font_file, font_size)
        x_offset = options["x_offset"]
        x_pos = f"w-{text_width + x_offset + pad_r}"

    elif align in (ffmpeg_burnins.TOP_LEFT, ffmpeg_burnins.BOTTOM_LEFT):
        x_pos = options["x_offset"] + pad_l

    # y position
    y_offset = options["y_offset"]
    if align in (
        ffmpeg_burnins.TOP_CENTERED,
        ffmpeg_burnins.TOP_RIGHT,
        ffmpeg_burnins.TOP_LEFT
    ):
        y_pos = y_offset + pad_t
    else:
        y_pos = f"h-{y_offset + ascent + descent + pad_b}"

    args["x"] = x_pos
    args["y"] = y_pos

    return args


def _drawtext(align, resolution, text, options):
    """
    :rtype: {'x': int, 'y': int}
    """
    text_args = get_drawtext_kwargs(align, resolution, text, options)
    return {"x": text_args["x"], "y": text_args["y"]}


ffmpeg_burnins._drawtext = _drawtext


def _get_ffprobe_data(source):
    """Reimplemented from otio burnins to be able use full path to ffprobe
    :param str source: source media file
    :rtype: [{}, ...]
    """
    command = get_ffmpeg_tool_args(
        "ffprobe",
        "-v", "quiet",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
        source
    )
    kwargs = {
        "stdout": subprocess.PIPE,
    }
    if platform.system().lower() == "windows":
        kwargs["creationflags"] = (
            subprocess.CREATE_NEW_PROCESS_GROUP
            | getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
    proc = subprocess.Popen(command, **kwargs)
    out = proc.communicate()[0]
    if proc.returncode != 0:
        raise RuntimeError("Failed to run: %s" % command)
    return json.loads(out)


class ModifiedBurnins(ffmpeg_burnins.Burnins):
    '''
    This is modification of OTIO FFmpeg Burnin adapter.
    - requires FFmpeg in PATH

    Offers 6 positions for burnin text. Each can be set with:
    - static text
    - frames
    - timecode

    Options - dictionary which sets the final look.
    - Datatypes explanation:
    <color> string format must be supported by FFmpeg.
        Examples: "#000000", "0x000000", "black"
    <font> must be accesible by ffmpeg = name of registered Font in system
        or path to font file.
        Examples: "Arial", "C:/Windows/Fonts/arial.ttf"

    - Possible keys:
    "opacity" - Opacity of text - <float, Range:0-1>
    "bg_opacity" - Opacity of background (box around text) - <float, Range:0-1>
    "bg_color" - Background color - <color>
    "bg_padding" - Background padding in pixels - <int>
    "x_offset" - offsets burnin vertically by entered pixels
        from border - <int>
    "y_offset" - offsets burnin horizontally by entered pixels
        from border - <int>
    - x_offset & y_offset should be set at least to same value as bg_padding!!
    "font" - Font Family for text - <font>
    "font_size" - Font size in pixels - <int>
    "font_color" - Color of text - <color>
    "frame_offset" - Default start frame - <int>
        - required IF start frame is not set when using frames
          or timecode burnins

    On initializing class can be set General options through
        "options_init" arg.
    General options can be overridden when adding burnin.

    '''
    TOP_CENTERED = ffmpeg_burnins.TOP_CENTERED
    BOTTOM_CENTERED = ffmpeg_burnins.BOTTOM_CENTERED
    TOP_LEFT = ffmpeg_burnins.TOP_LEFT
    BOTTOM_LEFT = ffmpeg_burnins.BOTTOM_LEFT
    TOP_RIGHT = ffmpeg_burnins.TOP_RIGHT
    BOTTOM_RIGHT = ffmpeg_burnins.BOTTOM_RIGHT

    options_init = {
        'opacity': 1,
        'x_offset': 5,
        'y_offset': 5,
        'bg_padding': 5,
        'bg_opacity': 0.5,
        'font_size': 42
    }

    def __init__(
        self, source, ffprobe_data=None, options_init=None, first_frame=None
    ):
        if not ffprobe_data:
            ffprobe_data = _get_ffprobe_data(source)

        # Validate 'streams' before calling super to raise more specific
        #   error
        source_streams = ffprobe_data.get("streams")
        if not source_streams:
            raise ValueError((
                "Input file \"{}\" does not contain any streams"
                " with image/video content."
            ).format(source))

        self.ffprobe_data = ffprobe_data
        self.first_frame = first_frame
        self.input_args = []
        self.cleanup_paths = []

        super().__init__(source, source_streams)

        if options_init:
            self.options_init.update(options_init)

    def add_text(
        self,
        text,
        align,
        frame_start=None,
        frame_end=None,
        options=None,
    ):
        """
        Adding static text to a filter.

        :param str text: text to apply to the drawtext
        :param enum align: alignment, must use provided enum flags
        :param int frame_start: starting frame for burnins current frame
        :param dict options: recommended to use TextOptions
        """
        if not text:
            # do not add empty text, eg.: if it was using an optional part
            return

        if not options:
            options = ffmpeg_burnins.TextOptions(**self.options_init)

        options = options.copy()
        if frame_start is not None:
            options["frame_offset"] = frame_start

        # `frame_end` is only for meassurements of text position
        if frame_end is not None:
            options["frame_end"] = frame_end

        options["label"] = align
        self._add_burnin(text, align, options, DRAWTEXT)

    def add_timecode(
        self, align, frame_start=None, frame_end=None, frame_start_tc=None,
        text=None, options=None
    ):
        """
        Convenience method to create the frame number expression.

        :param enum align: alignment, must use provided enum flags
        :param int frame_start:  starting frame for burnins current frame
        :param int frame_start_tc:  starting frame for burnins timecode
        :param str text: text that will be before timecode
        :param dict options: recommended to use TimeCodeOptions
        """
        if not options:
            options = ffmpeg_burnins.TimeCodeOptions(**self.options_init)

        options = options.copy()
        if frame_start is not None:
            options["frame_offset"] = frame_start

        # `frame_end` is only for meassurements of text position
        if frame_end is not None:
            options["frame_end"] = frame_end

        if not frame_start_tc:
            frame_start_tc = options["frame_offset"]

        if not text:
            text = ""

        if not options.get("fps"):
            options["fps"] = self.frame_rate

        if isinstance(frame_start_tc, str):
            options["timecode"] = frame_start_tc
        else:
            options["timecode"] = ffmpeg_burnins._frames_to_timecode(
                frame_start_tc,
                self.frame_rate
            )

        self._add_burnin(text, align, options, TIMECODE)

    def add_per_frame_text(
        self,
        text,
        align,
        frame_start,
        frame_end,
        listed_keys,
        options=None
    ):
        """Add text that changes per frame.

        Args:
            text (str): Template string with unfilled keys that are changed
                per frame.
            align (str): Alignment of text.
            frame_start (int): Starting frame for burnins current frame.
            frame_end (int): Ending frame for burnins current frame.
            listed_keys (list): List of keys that are changed per frame.
            options (Optional[dict]): Options to affect style of burnin.
        """

        if not options:
            options = ffmpeg_burnins.TimeCodeOptions(**self.options_init)

        options = options.copy()
        if frame_start is None:
            frame_start = options["frame_offset"]

        # `frame_end` is only for meassurements of text position
        if frame_end is None:
            frame_end = options["frame_end"]

        fps = options.get("fps")
        if not fps:
            fps = self.frame_rate

        text_for_size = text
        if CURRENT_FRAME_SPLITTER in text:
            expr = self._get_current_frame_expression(frame_start, frame_end)
            if expr is None:
                expr = MISSING_KEY_VALUE
                text_for_size = text_for_size.replace(
                    CURRENT_FRAME_SPLITTER, MISSING_KEY_VALUE)
            text = text.replace(CURRENT_FRAME_SPLITTER, expr)

        # Find longest list with values
        longest_list_len = max(
            len(item["values"]) for item in listed_keys.values()
        )
        # Where to store formatted values per frame by key
        new_listed_keys = [{} for _ in range(longest_list_len)]
        # Find the longest value per fill key.
        #   The longest value is used to determine size of burnin box.
        longest_value_by_key = {}
        for key, item in listed_keys.items():
            values = item["values"]
            # Fill the missing values from the longest list with the last
            #   value to make sure all values have same "frame count"
            last_value = values[-1] if values else ""
            for _ in range(longest_list_len - len(values)):
                values.append(last_value)

            # Prepare dictionary structure for nestes values
            # - last key is overriden on each frame loop
            item_keys = list(item["keys"])
            fill_data = {}
            sub_value = fill_data
            last_item_key = item_keys.pop(-1)
            for item_key in item_keys:
                sub_value[item_key] = {}
                sub_value = sub_value[item_key]

            # Fill value per frame
            key_max_len = 0
            key_max_value = ""
            for value, new_values in zip(values, new_listed_keys):
                sub_value[last_item_key] = value
                try:
                    value = key.format_map(sub_value)
                except (TypeError, KeyError, ValueError):
                    value = MISSING_KEY_VALUE
                new_values[key] = value

                value_len = len(value)
                if value_len > key_max_len:
                    key_max_value = value
                    key_max_len = value_len

            # Store the longest value
            longest_value_by_key[key] = key_max_value

        # Make sure the longest value of each key is replaced for text size
        #   calculation
        for key, value in longest_value_by_key.items():
            text_for_size = text_for_size.replace(key, value)

        # Create temp file with instructions for each frame of text
        lines = []
        for frame, value in enumerate(new_listed_keys):
            seconds = float(frame) / fps
            # Escape special character
            new_text = text
            for _key, _value in value.items():
                _value = str(_value)
                new_text = new_text.replace(_key, str(_value))

            new_text = (
                str(new_text)
                .replace("\\", "\\\\")
                .replace(",", "\\,")
                .replace(":", "\\:")
            )
            lines.append(
                f"{seconds} drawtext@{align} reinit text='{new_text}';")

        with tempfile.NamedTemporaryFile(
            prefix="ayon_burnin_", mode="w", delete=False,
        ) as temp:
            path = temp.name
            temp.write("\n".join(lines))

        self.cleanup_paths.append(path)
        self.filters["drawtext"].append("sendcmd=f='{}'".format(
            path.replace("\\", "/").replace(":", "\\:")
        ))
        self.add_text(text_for_size, align, frame_start, frame_end, options)

    def _get_current_frame_expression(self, frame_start, frame_end):
        if frame_start is None:
            return None
        return (
            "%{eif:n+" + str(frame_start)
            + ":d:" + str(len(str(frame_end))) + "}"
        )

    def _add_burnin(self, text, align, options, draw):
        """
        Generic method for building the filter flags.
        :param str text: text to apply to the drawtext
        :param enum align: alignment, must use provided enum flags
        :param dict options:
        """

        final_text = text
        text_for_size = text
        if CURRENT_FRAME_SPLITTER in text:
            frame_start = options["frame_offset"]
            frame_end = options.get("frame_end", frame_start)
            expr = self._get_current_frame_expression(frame_start, frame_end)
            if expr is not None:
                max_length = len(str(frame_end))
                # Use number '8' length times for replacement
                size_replacement = max_length * "8"
            else:
                expr = size_replacement = MISSING_KEY_VALUE

            final_text = final_text.replace(
                CURRENT_FRAME_SPLITTER, expr
            )
            text_for_size = text_for_size.replace(
                CURRENT_FRAME_SPLITTER, size_replacement
            )

        timecode_text = options.get("timecode") or ""
        text_for_size += timecode_text

        font_path = options.get("font")
        if not font_path or not os.path.exists(font_path):
            options["font"] = ffmpeg_burnins.FONT

        drawtext_kwargs = get_drawtext_kwargs(
            align,
            self.resolution,
            text_for_size,
            options
        )

        final_text = final_text.replace(",", r"\,").replace(':', r'\:')
        drawtext_kwargs["text"] = f"'{final_text}'"

        args = ":".join(f"{k}={v}" for k, v in drawtext_kwargs.items())
        drawtext = draw % {
            **options,
            "args": args,
            "label": align,
        }

        self.filters["drawtext"].append(drawtext)

    def command(self, output=None, args=None, overwrite=False):
        """
        Generate the entire FFMPEG command.

        :param str output: output file
        :param str args: additional FFMPEG arguments
        :param bool overwrite: overwrite the output if it exists
        :returns: completed command
        :rtype: str
        """
        output = '"{}"'.format(output or '')
        if overwrite:
            output = '-y {}'.format(output)

        filters = ""
        filter_string = self.filter_string
        if filter_string:
            with tempfile.NamedTemporaryFile(
                prefix="ayon_burnin_", mode="w", delete=False
            ) as temp:
                temp.write(filter_string)
                filters_path = temp.name

            # "-filter_script" was removed in FFmpeg 9 in favor of "-/filter"
            if is_ffmpeg_option_supported("filter_script"):
                filters = f'-filter_script:v "{filters_path}"'
            else:
                filters = f'-/filter:v "{filters_path}"'

            print("Filters:", filter_string)
            self.cleanup_paths.append(filters_path)

        if self.first_frame is not None:
            start_number_arg = "-start_number {}".format(self.first_frame)
            self.input_args.append(start_number_arg)
            if "start_number" not in args:
                if not args:
                    args = start_number_arg
                else:
                    args = " ".join((start_number_arg, args))

        input_args = ""
        if self.input_args:
            input_args = " {}".format(" ".join(self.input_args))

        return (FFMPEG % {
            'input_args': input_args,
            'input': self.source,
            'output': output,
            'args': '%s ' % args if args else '',
            'filters': filters
        }).strip()

    def render(self, output, args=None, overwrite=False, **kwargs):
        """
        Render the media to a specified destination.

        :param str output: output file
        :param str args: additional FFMPEG arguments
        :param bool overwrite: overwrite the output if it exists
        """
        if not overwrite and os.path.exists(output):
            raise RuntimeError("Destination '%s' exists, please "
                               "use overwrite" % output)

        is_sequence = "%" in output

        command = self.command(
            output=output,
            args=args,
            overwrite=overwrite
        )
        print("Launching command: {}".format(command))

        use_shell = True
        try:
            test_proc = subprocess.Popen(
                f"{FFMPEG_EXE_COMMAND} --help", shell=True
            )
            test_proc.wait()
        except BaseException:
            use_shell = False

        kwargs = {
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "shell": use_shell,
        }
        proc = subprocess.Popen(command, **kwargs)

        _stdout, _stderr = proc.communicate()
        if _stdout:
            print(_stdout.decode("utf-8", errors="backslashreplace"))

        # This will probably never happen as ffmpeg use stdout
        if _stderr:
            print(_stderr.decode("utf-8", errors="backslashreplace"))

        if proc.returncode != 0:
            raise RuntimeError(
                "Failed to render '{}': {}'".format(output, command)
            )
        if is_sequence:
            output = output % kwargs.get("duration")

        if not os.path.exists(output):
            raise RuntimeError(
                "Failed to generate this f*cking file '%s'" % output
            )

        for path in self.cleanup_paths:
            if os.path.exists(path):
                os.remove(path)


def example(input_path, output_path):
    options_init = {
        'opacity': 1,
        'x_offset': 10,
        'y_offset': 10,
        'bg_padding': 10,
        'bg_opacity': 0.5,
        'font_size': 52
    }
    # Options init sets burnin look
    burnin = ModifiedBurnins(input_path, options_init=options_init)
    # Static text
    burnin.add_text('My Text', ModifiedBurnins.TOP_CENTERED)
    # Datetime
    burnin.add_text('%d-%m-%y', ModifiedBurnins.TOP_RIGHT)
    # Start render (overwrite output file if exist)
    burnin.render(output_path, overwrite=True)


def get_per_frame_timecodes(start_timecode, frame_offsets, fps):
    """Timecodes counted from a start timecode like ffmpeg 'drawtext' does.

    Args:
        start_timecode (str): Timecode of first frame, e.g. "01:00:00:00".
        frame_offsets (Iterable[int]): Offset of each frame from the first
            frame.
        fps (float): Frame rate.

    Returns:
        list[str]: Timecode for each frame offset.
    """
    hours, minutes, seconds, frames = (
        int(value)
        for value in start_timecode.replace(";", ":").split(":")
    )
    tc_rate = int(fps + 0.5)
    start_frame = ((hours * 60 + minutes) * 60 + seconds) * tc_rate + frames
    return [
        ffmpeg_burnins._frames_to_timecode(start_frame + offset, tc_rate)
        for offset in frame_offsets
    ]


def prepare_fill_values(burnin_template, data):
    """Prepare values that will be filled instead of burnin template.

    Args:
        burnin_template (str): Burnin template string.
        data (dict[str, Any]): Data that will be used to fill template.

    Returns:
        tuple[dict[str, dict[str, Any]], dict[str, Any], set[str]]: Filled
            values that can be used as are, listed values that have different
            value per frame and missing keys that are not present in data.
    """

    fill_values = {}
    listed_keys = {}
    missing_keys = set()

    for item in Formatter().parse(burnin_template):
        _, field_name, format_spec, conversion = item
        if not field_name:
            continue
        # Calculate nested keys '{project[name]}' -> ['project', 'name']
        keys = [key.rstrip("]") for key in field_name.split("[")]
        # Calculate original full key for replacement
        conversion = f"!{conversion}" if conversion else ""
        format_spec = f":{format_spec}" if format_spec else ""
        orig_key = f"{{{field_name}{conversion}{format_spec}}}"

        key_value = data
        try:
            for key in keys:
                key_value = key_value[key]

            if isinstance(key_value, list):
                listed_keys[orig_key] = {
                    "values": key_value,
                    "keys": keys}
            else:
                fill_values[orig_key] = orig_key.format_map(data)
        except (KeyError, TypeError):
            missing_keys.add(orig_key)
            continue
    return fill_values, listed_keys, missing_keys


def burnins_from_data(
    input_path,
    output_path,
    data,
    codec_data=None,
    options=None,
    burnin_values=None,
    overwrite=True,
    full_input_path=None,
    first_frame=None,
    source_ffmpeg_cmd=None,
):
    """This method adds burnins to video/image file based on presets setting.

    Extension of output MUST be same as input. (mov -> mov, avi -> avi,...)

    Args:
        input_path (str): Full path to input file where burnins should be add.
        output_path (str): Full path to output file where output will be
            rendered.
        data (dict): Data required for burnin settings (more info below).
        codec_data (list): All codec related arguments in list.
        options (dict): Options for burnins.
        burnin_values (dict): Contain positioned values.
        overwrite (bool): Output will be overwritten if already exists,
            True by default.

    Presets must be set separately. Should be dict with 2 keys:
    - "options" - sets look of burnins - colors, opacity,...
        (more info: ModifiedBurnins doc)
                - *OPTIONAL* default values are used when not included
    - "burnins" - contains dictionary with burnins settings
                - *OPTIONAL* burnins won't be added (easier is not to use this)
        - each key of "burnins" represents Alignment,
        there are 6 possibilities:
            TOP_LEFT        TOP_CENTERED        TOP_RIGHT
            BOTTOM_LEFT     BOTTOM_CENTERED     BOTTOM_RIGHT
        - value must be string with text you want to burn-in
        - text may contain specific formatting keys (exmplained below)

    Requirement of *data* keys is based on presets.
    - "frame_start" - is required when "timecode" or "current_frame" ins keys
    - "frame_start_tc" - when "timecode" should start with different frame
    - *keys for static text*

    EXAMPLE:
    preset = {
        "options": {*OPTIONS FOR LOOK*},
        "burnins": {
            "TOP_LEFT": "static_text",
            "TOP_RIGHT": "{shot}",
            "BOTTOM_LEFT": "TC: {timecode}",
            "BOTTOM_RIGHT": "{frame_start}{current_frame}"
        }
    }

    For this preset we'll need at least this data:
    data = {
        "frame_start": 1001,
        "shot": "sh0010"
    }

    When Timecode should start from 1 then data need:
    data = {
        "frame_start": 1001,
        "frame_start_tc": 1,
        "shot": "sh0010"
    }
    """
    ffprobe_data = None
    if full_input_path:
        ffprobe_data = _get_ffprobe_data(full_input_path)

    burnin = ModifiedBurnins(input_path, ffprobe_data, options, first_frame)

    frame_start = data.get("frame_start")
    frame_end = data.get("frame_end")
    frame_start_tc = data.get('frame_start_tc', frame_start)

    video_stream = None
    for stream in burnin._streams:
        if stream.get("codec_type") == "video":
            video_stream = stream
            break

    if video_stream is None:
        raise ValueError("Source didn't have video stream.")

    if "resolution_width" not in data:
        data["resolution_width"] = video_stream.get(
            "width", MISSING_KEY_VALUE)

    if "resolution_height" not in data:
        data["resolution_height"] = video_stream.get(
            "height", MISSING_KEY_VALUE)

    r_frame_rate = video_stream.get("r_frame_rate", "0/0")
    if "fps" not in data:
        data["fps"] = convert_ffprobe_fps_value(r_frame_rate)

    current_frames = data.get(CURRENT_FRAME_KEY[1:-1])

    # Check frame start and add expression if is available
    if frame_start is not None:
        data[CURRENT_FRAME_KEY[1:-1]] = CURRENT_FRAME_SPLITTER

    start_timecode = frame_start_tc
    if frame_start_tc is not None:
        data[TIMECODE_KEY[1:-1]] = TIMECODE_KEY
        if not isinstance(frame_start_tc, str):
            start_timecode = ffmpeg_burnins._frames_to_timecode(
                frame_start_tc, burnin.frame_rate
            )

    # Explicit frame numbers (e.g. sequence with gaps) are drawn per frame
    frame_offsets = None
    if isinstance(current_frames, list) and frame_start is not None:
        padding = len(str(frame_end))
        data[CURRENT_FRAME_KEY[1:-1]] = [
            str(frame).zfill(padding) for frame in current_frames
        ]
        frame_offsets = [frame - frame_start for frame in current_frames]
        if start_timecode is not None:
            data[TIMECODE_KEY[1:-1]] = get_per_frame_timecodes(
                start_timecode, frame_offsets, burnin.frame_rate
            )

    source_timecode = video_stream.get("timecode")
    if source_timecode is None:
        source_timecode = video_stream.get("tags", {}).get("timecode")

    # Use "format" key from ffprobe data
    #   - this is used e.g. in mxf extension
    if source_timecode is None:
        input_format = burnin.ffprobe_data.get("format") or {}
        source_timecode = input_format.get("timecode")
        if source_timecode is None:
            source_timecode = input_format.get("tags", {}).get("timecode")

    if source_timecode is not None:
        data[SOURCE_TIMECODE_KEY[1:-1]] = SOURCE_TIMECODE_KEY
        if frame_offsets is not None:
            data[SOURCE_TIMECODE_KEY[1:-1]] = get_per_frame_timecodes(
                source_timecode, frame_offsets, burnin.frame_rate
            )

    clean_up_paths = []
    for align_text, value in burnin_values.items():
        if not value:
            continue

        if isinstance(value, dict):
            raise TypeError((
                "Expected string, number or list type."
                " Got: {} - \"{}\""
                " (Make sure you have new burnin presets)."
            ).format(str(type(value)), str(value)))

        align = None
        align_text = align_text.strip().lower()
        if align_text == "top_left":
            align = ModifiedBurnins.TOP_LEFT
        elif align_text == "top_centered":
            align = ModifiedBurnins.TOP_CENTERED
        elif align_text == "top_right":
            align = ModifiedBurnins.TOP_RIGHT
        elif align_text == "bottom_left":
            align = ModifiedBurnins.BOTTOM_LEFT
        elif align_text == "bottom_centered":
            align = ModifiedBurnins.BOTTOM_CENTERED
        elif align_text == "bottom_right":
            align = ModifiedBurnins.BOTTOM_RIGHT

        has_timecode = TIMECODE_KEY in value
        # Replace with missing key value if frame_start_tc is not set
        if frame_start_tc is None and has_timecode:
            has_timecode = False
            print(
                "`frame_start` and `frame_start_tc`"
                " are not set in entered data."
            )
            value = value.replace(TIMECODE_KEY, MISSING_KEY_VALUE)

        has_source_timecode = SOURCE_TIMECODE_KEY in value
        if source_timecode is None and has_source_timecode:
            has_source_timecode = False
            print("Source does not have set timecode value.")
            value = value.replace(SOURCE_TIMECODE_KEY, MISSING_KEY_VALUE)

        # Remove optional parts for which are data not available
        value_t = StringTemplate(value)
        value = value_t.remove_optional_parts_for_data(data)

        # Failsafe for missing keys.
        fill_values, listed_keys, missing_keys = prepare_fill_values(
            value, data
        )

        for key in missing_keys:
            value = value.replace(key, MISSING_KEY_VALUE)

        if listed_keys:
            frame_count = max(
                len(item["values"]) for item in listed_keys.values()
            )
            if frame_start is not None and frame_end is not None:
                frame_count = max(frame_count, frame_end - frame_start + 1)
            for key, timecode in (
                (TIMECODE_KEY, start_timecode),
                (SOURCE_TIMECODE_KEY, source_timecode),
            ):
                if key not in fill_values:
                    continue
                fill_values.pop(key)
                listed_keys[key] = {
                    "values": get_per_frame_timecodes(
                        timecode, range(frame_count), burnin.frame_rate
                    ),
                    "keys": [key[1:-1]],
                }
            for key, key_value in fill_values.items():
                if key == CURRENT_FRAME_KEY:
                    key_value = CURRENT_FRAME_SPLITTER
                value = value.replace(key, str(key_value))
            burnin.add_per_frame_text(
                value, align, frame_start, frame_end, listed_keys
            )
            continue

        # Handle timecode differently
        if has_source_timecode:
            args = [align, frame_start, frame_end, source_timecode]
            if not value.startswith(SOURCE_TIMECODE_KEY):
                value_items = value.split(SOURCE_TIMECODE_KEY)
                text = value_items[0].format_map(data)
                args.append(text)

            burnin.add_timecode(*args)
            continue

        if has_timecode:
            args = [align, frame_start, frame_end, frame_start_tc]
            if not value.startswith(TIMECODE_KEY):
                value_items = value.split(TIMECODE_KEY)
                text = value_items[0].format_map(data)
                args.append(text)

            burnin.add_timecode(*args)
            continue

        text = value.format_map(data)

        burnin.add_text(text, align, frame_start, frame_end)

    ffmpeg_args = []
    if codec_data:
        # Use codec definition from method arguments
        ffmpeg_args = codec_data
        ffmpeg_args.append("-g 1")

    else:
        ffmpeg_args.extend(
            get_ffmpeg_format_args(burnin.ffprobe_data, source_ffmpeg_cmd)
        )
        ffmpeg_args.extend(
            get_ffmpeg_codec_args(burnin.ffprobe_data, source_ffmpeg_cmd)
        )
        # Use arguments from source if are available source arguments
        if source_ffmpeg_cmd:
            copy_args = (
                "-metadata",
                "-metadata:s:v:0",
            )
            args = source_ffmpeg_cmd.split(" ")
            for idx, arg in enumerate(args):
                if arg in copy_args:
                    ffmpeg_args.extend([arg, args[idx + 1]])

    # Use group one (same as `-intra` argument, which is deprecated)
    ffmpeg_args_str = " ".join(ffmpeg_args)
    burnin.render(
        output_path, args=ffmpeg_args_str, overwrite=overwrite, **data
    )
    for path in clean_up_paths:
        os.remove(path)


if __name__ == "__main__":
    print("* Burnin script started")
    in_data_json_path = sys.argv[-1]
    with open(in_data_json_path, "r") as file_stream:
        in_data = json.load(file_stream)

    burnins_from_data(
        in_data["input"],
        in_data["output"],
        in_data["burnin_data"],
        codec_data=in_data.get("codec"),
        options=in_data.get("options"),
        burnin_values=in_data.get("values"),
        full_input_path=in_data.get("full_input_path"),
        first_frame=in_data.get("first_frame"),
        source_ffmpeg_cmd=in_data.get("ffmpeg_cmd")
    )
    print("* Burnin script has finished")
