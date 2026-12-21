from __future__ import annotations
import os
import re
import logging
import json
import collections
import tempfile
import subprocess
import platform
import warnings
import functools
from dataclasses import dataclass
from typing import (
    Any,
    BinaryIO,
    Callable,
    Iterator,
    Literal,
    Sequence,
    TypeVar,
    overload,
)

import xml.etree.ElementTree

import clique

from .execute import run_subprocess
from .vendor_bin_utils import (
    get_ffmpeg_tool_args,
    get_ffmpeg_available_encoders,
    get_oiio_tool_args,
    is_oiio_supported,
)
from .log import Logger

# Max length of string that is supported by ffmpeg
MAX_FFMPEG_STRING_LEN = 8196
# Not allowed symbols in attributes for ffmpeg
NOT_ALLOWED_FFMPEG_CHARS = ("\"", )

# OIIO known xml tags
STRING_TAGS = {
    "format"
}
INT_TAGS = {
    "x", "y", "z",
    "width", "height", "depth",
    "full_x", "full_y", "full_z",
    "full_width", "full_height", "full_depth",
    "tile_width", "tile_height", "tile_depth",
    "nchannels",
    "alpha_channel",
    "z_channel",
    "deep",
    "subimages",
}

XML_CHAR_REF_REGEX_HEX = re.compile(r"&#x?[0-9a-fA-F]+;")

# Regex to parse array attributes
ARRAY_TYPE_REGEX = re.compile(r"^(int|float|string)\[\d+\]$")

IMAGE_EXTENSIONS = {
    ".ani", ".anim", ".apng", ".art", ".bmp", ".bpg", ".bsave",
    ".cal", ".cin", ".cpc", ".cpt", ".dds", ".dng", ".dpx", ".ecw", ".exr",
    ".fits", ".flic", ".flif", ".fpx", ".gif", ".hdri", ".hevc",
    ".icer", ".icns", ".ico", ".cur", ".ics", ".ilbm", ".jbig", ".jbig2",
    ".jng", ".jpeg", ".jpeg-ls", ".jpeg-hdr", ".2000", ".jpg",
    ".kra", ".logluv", ".mng", ".miff", ".nrrd", ".ora",
    ".pam", ".pbm", ".pgm", ".ppm", ".pnm", ".pcx", ".pgf",
    ".pictor", ".png", ".psd", ".psb", ".psp", ".qtvr",
    ".ras", ".rgbe", ".sgi", ".sxr", ".tga",
    ".tif", ".tiff", ".tiff/ep", ".tiff/it", ".ufo", ".ufp",
    ".wbmp", ".webp", ".xr", ".xt", ".xbm", ".xcf", ".xpm", ".xwd"
}

VIDEO_EXTENSIONS = {
    ".3g2", ".3gp", ".amv", ".asf", ".avi", ".drc", ".f4a", ".f4b",
    ".f4p", ".f4v", ".flv", ".gif", ".gifv", ".m2v", ".m4p", ".m4v",
    ".mkv", ".mng", ".mov", ".mp2", ".mp4", ".mpe", ".mpeg", ".mpg",
    ".mpv", ".mxf", ".nsv", ".ogg", ".ogv", ".qt", ".rm", ".rmvb",
    ".roq", ".svi", ".vob", ".webm", ".wmv", ".yuv"
}

_F = TypeVar("_F", bound=Callable[..., Any])


@overload
def deprecated(new_destination: _F) -> _F:
    ...


@overload
def deprecated(new_destination: str | None) -> Callable[[_F], _F]:
    ...


def deprecated(
    new_destination: _F | str | None,
) -> _F | Callable[[_F], _F]:
    """Mark functions as deprecated.

    It will result in a warning being emitted when the function is used.
    """

    func = None
    if callable(new_destination):
        func = new_destination
        new_destination = None

    def _decorator(decorated_func: _F) -> _F:
        if new_destination is None:
            warning_message = (
                " Please check content of deprecated function to figure out"
                " possible replacement."
            )
        else:
            warning_message = " Please replace your usage with '{}'.".format(
                new_destination
            )

        @functools.wraps(decorated_func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            warnings.simplefilter("always", DeprecationWarning)
            warnings.warn(
                (
                    "Call to deprecated function '{}'"
                    "\nFunction was moved or removed.{}"
                ).format(decorated_func.__name__, warning_message),
                category=DeprecationWarning,
                stacklevel=4
            )
            return decorated_func(*args, **kwargs)
        return wrapper  # type: ignore[return-value]

    if func is None:
        return _decorator
    return _decorator(func)


class MissingRGBAChannelsError(ValueError):
    """Raised when we can't find channels to use as RGBA for conversion in
    input media.

    This may be other channels than solely RGBA, like Z-channel. The error is
    raised when no matching 'reviewable' channel was found.
    """


def get_transcode_temp_directory() -> str:
    """Creates temporary folder for transcoding.

    Its local, in case of farm it is 'local' to the farm machine.

    Should be much faster, needs to be cleaned up later.
    """
    return os.path.normpath(
        tempfile.mkdtemp(prefix="op_transcoding_")
    )


@overload
def get_oiio_info_for_input(
    filepath: str,
    *,
    subimages: Literal[False] = False,
    verbose: bool = True,
    logger: logging.Logger | logging.LoggerAdapter | None = None,
) -> dict[str, Any]:
    ...


@overload
def get_oiio_info_for_input(
    filepath: str,
    *,
    subimages: Literal[True],
    verbose: bool = True,
    logger: logging.Logger | logging.LoggerAdapter | None = None,
) -> list[dict[str, Any]]:
    ...


@overload
def get_oiio_info_for_input(
    filepath: str,
    *,
    subimages: bool = False,
    verbose: bool = True,
    logger: logging.Logger | logging.LoggerAdapter | None = None,
) -> dict[str, Any] | list[dict[str, Any]]:
    ...


def get_oiio_info_for_input(
    filepath: str,
    *,
    subimages: bool = False,
    verbose: bool = True,
    logger: logging.Logger | logging.LoggerAdapter | None = None,
) -> dict[str, Any] | list[dict[str, Any]]:
    """Call oiiotool to get information about input and return stdout.

    Args:
        filepath (str): Path to file.
        subimages (bool): include info about subimages in the output.
        verbose (bool): get the full metadata about each input image.
        logger (logging.Logger | logging.LoggerAdapter | None): Logger used for
            logging.

    Stdout should contain xml format string.
    """
    args = get_oiio_tool_args(
        "oiiotool",
        "--info",
    )
    if verbose:
        args.append("-v")
    if subimages:
        args.append("-a")

    args.extend(["-i:infoformat=xml", filepath])

    output = run_subprocess(args, logger=logger)
    output = output.replace("\r\n", "\n")

    xml_started = False
    subimages_lines = []
    lines = []
    for line in output.split("\n"):
        if not xml_started:
            if not line.startswith("<"):
                continue
            xml_started = True

        if xml_started:
            lines.append(line)
            if line == "</ImageSpec>":
                subimages_lines.append(lines)
                lines = []
                xml_started = False

    if not subimages_lines:
        raise ValueError(
            "Failed to read input file \"{}\".\nOutput:\n{}".format(
                filepath, output
            )
        )

    output = []
    for subimage_lines in subimages_lines:
        xml_text = "\n".join(subimage_lines)
        output.append(parse_oiio_xml_output(xml_text, logger=logger))

    if subimages:
        return output
    return output[0]


class RationalToInt:
    """Rational value stored as division of 2 integers using string."""

    def __init__(self, string_value: str) -> None:
        parts = string_value.split("/")
        top = float(parts[0])
        bottom = 1.0
        if len(parts) != 1:
            bottom = float(parts[1])

        self._value = float(top) / float(bottom)
        self._string_value = string_value

    @property
    def value(self) -> float:
        return self._value

    @property
    def string_value(self) -> str:
        return self._string_value

    def __format__(self, *args: Any, **kwargs: Any) -> str:
        return self._string_value.__format__(*args, **kwargs)

    def __float__(self) -> float:
        return self._value

    def __str__(self) -> str:
        return self._string_value

    def __repr__(self) -> str:
        return "<{}> {}".format(self.__class__.__name__, self._string_value)


def convert_value_by_type_name(
    value_type: str,
    value: str,
    logger: logging.Logger | logging.LoggerAdapter | None = None,
) -> Any:
    """Convert value to proper type based on type name.

    In some cases value types have custom python class.
    """
    if logger is None:
        logger = Logger.get_logger(__name__)

    # Simple types
    if value_type == "string":
        return value

    if value_type == "int":
        return int(value)

    if value_type in ("float", "double"):
        return float(value)

    # Vectors will probably have more types
    if value_type in ("vec2f", "float2", "float2d"):
        return [float(item) for item in value.split(",")]

    # Matrix should be always have square size of element 3x3, 4x4
    # - are returned as list of lists
    if value_type in ("matrix", "matrixd"):
        output: list[Any] = []
        parts = value.split(",")
        parts_len = len(parts)
        if parts_len == 1:
            divisor = 1
        elif parts_len == 4:
            divisor = 2
        elif parts_len == 9:
            divisor = 3
        elif parts_len == 16:
            divisor = 4
        else:
            logger.info("Unknown matrix resolution {}. Value: \"{}\"".format(
                parts_len, value
            ))
            for part in parts:
                output.append(float(part))
            return output

        # Values are in row-major order
        for idx, item in enumerate(parts):
            if idx % divisor == 0:
                output.append([])
            output[-1].append(float(item))
        return output

    if value_type == "rational2i":
        return RationalToInt(value)

    if value_type in ("vector", "vectord"):
        parts = [part.strip() for part in value.split(",")]
        output = []
        for part in parts:
            if part == "-nan":
                output.append(None)
                continue
            try:
                part = float(part)
            except ValueError:
                pass
            output.append(part)
        return output

    if value_type == "timecode":
        return value

    # Array of other types is converted to list
    re_result = ARRAY_TYPE_REGEX.findall(value_type)
    if re_result:
        array_type = re_result[0]
        output = []
        for item in value.split(","):
            output.append(
                convert_value_by_type_name(array_type, item, logger=logger)
            )
        return output

    logger.debug((
        "Dev note (missing implementation):"
        " Unknown attrib type \"{}\". Value: {}"
    ).format(value_type, value))
    return value


def parse_oiio_xml_output(
    xml_string: str,
    logger: logging.Logger | logging.LoggerAdapter | None = None,
) -> dict[str, Any]:
    """Parse xml output from OIIO info command."""
    output: dict[str, Any] = {}
    if not xml_string:
        return output

    # Fix values with ampresand (lazy fix)
    # - oiiotool exports invalid xml which ElementTree can't handle
    #   e.g. "&#01;"
    # WARNING: this will affect even valid character entities. If you need
    #   those values correctly, this must take care of valid character ranges.
    #   See https://github.com/pypeclub/OpenPype/pull/2729
    matches = XML_CHAR_REF_REGEX_HEX.findall(xml_string)
    for match in matches:
        new_value = match.replace("&", "&amp;")
        xml_string = xml_string.replace(match, new_value)

    if logger is None:
        logger = Logger.get_logger("OIIO-xml-parse")

    tree = xml.etree.ElementTree.fromstring(xml_string)
    attribs: dict[str, Any] = {}
    output["attribs"] = attribs
    for child in tree:
        tag_name = child.tag
        if tag_name == "attrib":
            attrib_def = child.attrib
            value = convert_value_by_type_name(
                attrib_def["type"], child.text, logger=logger
            )

            attribs[attrib_def["name"]] = value
            continue

        # Channels are stored as tex on each child
        if tag_name == "channelnames":
            value = []
            for channel in child:
                value.append(channel.text)

        # Convert known integer type tags to int
        elif tag_name in INT_TAGS:
            value = int(child.text)

        # Keep value of known string tags
        elif tag_name in STRING_TAGS:
            value = child.text

        # Keep value as text for unknown tags
        # - feel free to add more tags
        else:
            value = child.text
            logger.debug((
                "Dev note (missing implementation):"
                " Unknown tag \"{}\". Value \"{}\""
            ).format(tag_name, value))

        output[child.tag] = value

    return output


def get_review_info_by_layer_name(
    channel_names: list[str],
    *,
    review_layers: list[str] | None = None
) -> list[dict[str, Any]]:
    """Get channels info grouped by layer name.

    Finds all layers in channel names and returns list of dictionaries with
    information about channels in layer.
    Example output (not real world example):
        [
            {
                "name": "Main",
                "review_channels": {
                    "R": "Main.red",
                    "G": "Main.green",
                    "B": "Main.blue",
                    "A": None,
                }
            },
            {
                "name": "Composed",
                "review_channels": {
                    "R": "Composed.R",
                    "G": "Composed.G",
                    "B": "Composed.B",
                    "A": "Composed.A",
                }
            },
            ...
        ]

    This tries to find suitable outputs good for review purposes, by
    searching for channel names like RGBA, but also XYZ, Z, N, AR, AG, AB
    channels.

    Args:
        channel_names (list[str]): List of channel names.
        review_layers (list[str] | None): List of reviewable layers.

    Returns:
        list[dict[str, Any]]: List of channels information.
    """

    layer_names_order = []
    channels_by_layer_name: dict[str, dict[str, str]] = (
        collections.defaultdict(dict)
    )
    for channel_name in channel_names:
        layer_name = ""
        last_part = channel_name
        if "." in channel_name:
            layer_name, last_part = channel_name.rsplit(".", 1)

        # R, G, B, A or X, Y, Z, N, AR, AG, AB, RED, GREEN, BLUE, ALPHA
        channel = last_part.upper()
        if channel not in {
            # Detect RGBA channels
            "R", "G", "B", "A",
            # Support fully written out rgba channel names
            "RED", "GREEN", "BLUE", "ALPHA",
            # Allow detecting of x, y and z channels, and normal channels
            "X", "Y", "Z", "N",
            # red, green and blue alpha/opacity, for colored mattes
            "AR", "AG", "AB"
        }:
            continue

        if layer_name not in layer_names_order:
            layer_names_order.append(layer_name)

        channels_by_layer_name[layer_name][channel] = channel_name

    if review_layers is None:
        review_layers = []

    def _sort(_layer_name: str) -> int:
        # Put empty layer or 'rgba' to the beginning of the list
        # - if input has R, G, B, A channels they should be used for review
        for idx, layer in enumerate(review_layers):
            if re.match(layer, _layer_name):
                return idx - len(review_layers)

        if _layer_name == "rgba":
            return 0

        if _layer_name == "":
            return 1

        channels = channels_by_layer_name[_layer_name]
        if all(channel in channels for channel in "RGB"):
            return 2
        return 10
    layer_names_order.sort(key=_sort)

    output = []
    for layer_name in layer_names_order:
        channel_info = channels_by_layer_name[layer_name]

        alpha = channel_info.get("A")

        # RGB channels
        if all(channel in channel_info for channel in "RGB"):
            rgb = "R", "G", "B"

        # RGB channels using fully written out channel names
        elif all(
            channel in channel_info
            for channel in ("RED", "GREEN", "BLUE")
        ):
            rgb = "RED", "GREEN", "BLUE"
            alpha = channel_info.get("ALPHA")

        # XYZ channels (position pass)
        elif all(channel in channel_info for channel in "XYZ"):
            rgb = "X", "Y", "Z"

        # Colored mattes (as defined in OpenEXR Channel Name standards)
        elif all(channel in channel_info for channel in ("AR", "AG", "AB")):
            rgb = "AR", "AG", "AB"

        # Luminance channel (as defined in OpenEXR Channel Name standards)
        elif "Y" in channel_info:
            rgb = "Y", "Y", "Y"

        # Has only Z channel (Z-depth layer)
        elif "Z" in channel_info:
            rgb = "Z", "Z", "Z"

        # Has only A channel (Alpha layer)
        elif "A" in channel_info:
            rgb = "A", "A", "A"
            alpha = None

        else:
            # No reviewable channels found
            continue

        red = channel_info[rgb[0]]
        green = channel_info[rgb[1]]
        blue = channel_info[rgb[2]]
        output.append({
            "name": layer_name,
            "review_channels": {
                "R": red,
                "G": green,
                "B": blue,
                "A": alpha,
            }
        })
    return output


def get_convert_rgb_channels(
    channel_names: list[str],
    *,
    review_layers: list[str] | None = None,
) -> tuple[str, str, str, str | None] | None:
    """Get first available RGB(A) group from channels info.

    ## Examples
    ```
    # Ideal situation
    channels_info: [
        "R", "G", "B", "A"
    ]
    ```
    Result will be `("R", "G", "B", "A")`

    ```
    # Not ideal situation
    channels_info: [
        "beauty.red",
        "beauty.green",
        "beauty.blue",
        "depth.Z"
    ]
    ```
    Result will be `("beauty.red", "beauty.green", "beauty.blue", None)`

    Args:
        channel_names (list[str]): List of channel names.
        review_layers (list[str] | None): List of reviewable layers.

    Returns:
        NoneType | tuple[str, str, str, str | None]: Tuple of
            4 channel names defying channel names for R, G, B, A or None
            if there is not any layer with RGB combination.
    """
    channels_info = get_review_info_by_layer_name(
        channel_names, review_layers=review_layers
    )
    for item in channels_info:
        review_channels = item["review_channels"]
        return (
            review_channels["R"],
            review_channels["G"],
            review_channels["B"],
            review_channels["A"]
        )
    return None


def get_review_layer_name(
    src_filepath: str,
    *,
    review_layers: list[str] | None = None,
) -> str | None:
    """Find layer name that could be used for review.

    Args:
        src_filepath (str): Path to input file.
        review_layers (list[str] | None): List of reviewable layers.

    Returns:
        str | None: Layer name of None.
    """

    ext = os.path.splitext(src_filepath)[-1].lower()
    if ext != ".exr":
        return None

    # Load info about file from oiio tool
    input_info = get_oiio_info_for_input(
        src_filepath,
        verbose=False,
    )
    if not input_info:
        return None

    channel_names = input_info["channelnames"]
    channels_info = get_review_info_by_layer_name(
        channel_names, review_layers=review_layers
    )
    for item in channels_info:
        # Layer name can be '', when review channels are 'R', 'G', 'B'
        #   without layer
        return item["name"] or None
    return None


def should_convert_for_ffmpeg(
    src_filepath: str,
    *,
    review_layers: list[str] | None = None,
) -> bool | None:
    """Find out if input should be converted for ffmpeg.

    Currently cares only about exr inputs and is based on OpenImageIO.

    Args:
        src_filepath (str): Path to input file.
        review_layers (list[str] | None): List of reviewable layers.

    Returns:
        bool/NoneType: True if should be converted, False if should not and
            None if can't determine.
    """
    # Care only about exr at this moment
    ext = os.path.splitext(src_filepath)[-1].lower()
    if ext != ".exr":
        return False

    # Can't determine if should convert or not without oiio_tool
    if not is_oiio_supported():
        return None

    # Load info about file from oiio tool
    input_info = get_oiio_info_for_input(src_filepath)
    if not input_info:
        return None

    subimages = input_info.get("subimages")
    if subimages is not None and subimages > 1:
        return True

    # Check compression
    compression = input_info["attribs"].get("compression")
    if compression in ("dwaa", "dwab"):
        return True

    # Check channels
    channel_names = input_info["channelnames"]
    review_channels = get_convert_rgb_channels(
        channel_names,
        review_layers=review_layers
    )
    if review_channels is None:
        return None

    for attr_value in input_info["attribs"].values():
        if not isinstance(attr_value, str):
            continue

        if len(attr_value) > MAX_FFMPEG_STRING_LEN:
            return True

        for char in NOT_ALLOWED_FFMPEG_CHARS:
            if char in attr_value:
                return True
    return False


def _get_attributes_to_erase(
    input_info: dict[str, Any], logger: logging.Logger | logging.LoggerAdapter
) -> list[str]:
    """FFMPEG does not support some attributes in metadata."""
    erase_attrs: dict[str, str] = {}  # Attr name to reason mapping
    for attr_name, attr_value in input_info["attribs"].items():
        if not isinstance(attr_value, str):
            continue

        # Remove attributes that have string value longer than allowed length
        #   for ffmpeg or when contain prohibited symbols
        if len(attr_value) > MAX_FFMPEG_STRING_LEN:
            reason = f"has too long value ({len(attr_value)} chars)."
            erase_attrs[attr_name] = reason
            continue

        for char in NOT_ALLOWED_FFMPEG_CHARS:
            if char not in attr_value:
                continue
            reason = f"contains unsupported character \"{char}\"."
            erase_attrs[attr_name] = reason
            break

    for attr_name, reason in erase_attrs.items():
        logger.info(
            f"Removed attribute \"{attr_name}\" from metadata"
            f" because {reason}."
        )
    return list(erase_attrs.keys())


def convert_input_paths_for_ffmpeg(
    input_paths: list[str],
    output_dir: str,
    # TODO move 'review_layers' before logger
    logger: logging.Logger | logging.LoggerAdapter | None = None,
    *,
    review_layers: list[str] | None = None,
) -> None:
    """Convert source file to format supported in ffmpeg.

    Can currently convert only EXRs. The input filepaths should be files
    with same type. Information about input is loaded only from first found
    file.

    Filenames of input files are kept so make sure that output directory
    is not the same directory as input files have.
    - This way it can handle gaps and can keep input filenames without handling
        frame template

    Args:
        input_paths (list[str]): Paths that should be converted. It is
            expected that contains single file or image sequence of same type.
        output_dir (str): Path to directory where output will be rendered.
            Must not be same as input's directory.
        logger (logging.Logger | logging.LoggerAdapter | None): Logger used for
            logging.
        review_layers (list[str] | None): List of reviewable layers.

    Raises:
        ValueError: If input filepath has extension not supported by function.
            Currently, only ".exr" extension is supported.
    """
    if logger is None:
        logger = Logger.get_logger(__name__)

    first_input_path = input_paths[0]
    ext = os.path.splitext(first_input_path)[1].lower()

    if ext != ".exr":
        raise ValueError(
            "Function 'convert_input_paths_for_ffmpeg' currently supports"
            f" only \".exr\" extension. Got \"{ext}\"."
        )

    input_info = get_oiio_info_for_input(first_input_path, logger=logger)

    # Change compression only if source compression is "dwaa" or "dwab"
    #   - they're not supported in ffmpeg
    compression = input_info["attribs"].get("compression")
    if compression in ("dwaa", "dwab"):
        compression = "none"

    # Collect channels to export
    input_arg, channels_arg = get_oiio_input_and_channel_args(
        input_info, review_layers=review_layers
    )

    # Find which attributes to strip
    erase_attributes: list[str] = _get_attributes_to_erase(
        input_info, logger=logger
    )

    # clique.PATTERNS["frames"] supports only `.1001.exr` not `_1001.exr` so
    # we use a customized pattern.
    pattern = "[_.](?P<index>(?P<padding>0*)\\d+)\\.\\D+\\d?$"
    input_collections, input_remainder = clique.assemble(
        input_paths,
        patterns=[pattern],
        assume_padded_when_ambiguous=True,
    )
    input_items = list(input_collections)
    input_items.extend(input_remainder)
    for input_item in input_items:
        # Prepare subprocess arguments
        oiio_cmd = get_oiio_tool_args(
            "oiiotool",
            # Don't add any additional attributes
            "--nosoftwareattrib",
        )
        # Add input compression if available
        if compression:
            oiio_cmd.extend(["--compression", compression])

        # Convert a sequence of files using a single oiiotool command
        # using its sequence syntax
        if isinstance(input_item, clique.Collection):
            frames = input_item.format("{ranges}")
            oiio_cmd.extend([
                "--frames", frames,
                "--parallel-frames"
            ])
            # Use printf-style token ('%04d' or '%d' for unpadded frames)
            if input_item.padding != 0:
                input_item = input_item.format("{head}{padding}{tail}")
            else:
                head = input_item.format("{head}")
                tail = input_item.format("{tail}")
                padding_l = len(str(min(input_item.indexes)))
                padding = f"%{padding_l:0>2}d"
                input_item = f"{head}{padding}{tail}"
        elif not isinstance(input_item, str):
            raise TypeError(
                f"Input is not a string or Collection: {input_item}"
            )

        oiio_cmd.extend([
            input_arg, input_item,
            # Tell oiiotool which channels should be put to top stack
            #   (and output)
            "--ch", channels_arg,
            # Use first subimage
            "--subimage", "0"
        ])

        for attr_name in erase_attributes:
            oiio_cmd.extend(["--eraseattrib", attr_name])

        # Add last argument - path to output
        base_filename = os.path.basename(input_item)
        output_path = os.path.join(output_dir, base_filename)
        oiio_cmd.extend([
            "-o", output_path
        ])

        logger.debug("Conversion command: {}".format(" ".join(oiio_cmd)))
        run_subprocess(oiio_cmd, logger=logger)


# FFMPEG functions
def get_ffprobe_data(
    path_to_file: str,
    logger: logging.Logger | logging.LoggerAdapter | None = None,
) -> dict[str, Any]:
    """Load data about entered filepath via ffprobe.

    Args:
        path_to_file (str): absolute path
        logger (logging.Logger | logging.LoggerAdapter | None): injected
            logger, if empty new is created
    """
    if not logger:
        logger = Logger.get_logger(__name__)
    logger.debug(
        "Getting information about input \"{}\".".format(path_to_file)
    )
    ffprobe_args = get_ffmpeg_tool_args("ffprobe")
    args = ffprobe_args + [
        "-hide_banner",
        "-loglevel", "fatal",
        "-show_error",
        "-show_format",
        "-show_streams",
        "-show_programs",
        "-show_chapters",
        "-show_private_data",
        "-print_format", "json",
        path_to_file
    ]

    logger.debug("FFprobe command: {}".format(
        subprocess.list2cmdline(args)
    ))
    kwargs: dict[str, Any] = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
    }
    if platform.system().lower() == "windows":
        kwargs["creationflags"] = (
            subprocess.CREATE_NEW_PROCESS_GROUP
            | getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )

    popen = subprocess.Popen(args, **kwargs)

    popen_stdout, popen_stderr = popen.communicate()
    if popen_stdout:
        logger.debug("FFprobe stdout:\n{}".format(
            popen_stdout.decode("utf-8")
        ))

    if popen_stderr:
        logger.warning("FFprobe stderr:\n{}".format(
            popen_stderr.decode("utf-8")
        ))

    return json.loads(popen_stdout)


def get_ffprobe_streams(
    path_to_file: str,
    logger: logging.Logger | logging.LoggerAdapter | None = None,
) -> list[dict[str, Any]]:
    """Load streams from entered filepath via ffprobe.

    Args:
        path_to_file (str): absolute path
        logger (logging.Logger | logging.LoggerAdapter | None): injected
            logger, if empty new is created
    """
    return get_ffprobe_data(path_to_file, logger)["streams"]


def get_ffmpeg_format_args(
    ffprobe_data: dict[str, Any], source_ffmpeg_cmd: str | None = None
) -> list[str]:
    """Copy format from input metadata for output.

    Args:
        ffprobe_data(dict[str, Any]): Data received from ffprobe.
        source_ffmpeg_cmd(str | None): Command that created input if
            available.
    """
    input_format = ffprobe_data.get("format") or {}
    format_name = input_format.get("format_name") or ""
    if format_name == "mxf":
        return _ffmpeg_mxf_format_args(ffprobe_data, source_ffmpeg_cmd)
    if "mov" in format_name.split(","):
        return _ffmpeg_mov_format_args(ffprobe_data)
    return []


def _ffmpeg_mxf_format_args(
    ffprobe_data: dict[str, Any], source_ffmpeg_cmd: str | None
) -> list[str]:
    input_format = ffprobe_data["format"]
    format_tags = input_format.get("tags") or {}
    operational_pattern_ul = format_tags.get("operational_pattern_ul") or ""
    output: list[str] = []
    if operational_pattern_ul == "060e2b34.04010102.0d010201.10030000":
        output.extend(["-f", "mxf_opatom"])
    return output


def _ffmpeg_mov_format_args(ffprobe_data: dict[str, Any]) -> list[str]:
    output: list[str] = []
    filepath = ffprobe_data["format"].get("filename")
    if not filepath:
        return output

    atoms_info = _get_mov_atoms_info(filepath)
    movflags = []
    if atoms_info.moov_before_mdat:
        # Keep the file streamable if source was streamable
        movflags.append("faststart")
    if atoms_info.has_metadata_keys:
        # Custom metadata keys are not written without the flag
        movflags.append("use_metadata_tags")

    if movflags:
        # Add flags (prefixed with '+') instead of replacing them, so other
        #   '-movflags' arguments in the command are kept
        output.extend(["-movflags", "".join(f"+{f}" for f in movflags)])
    return output


@dataclass
class _MovAtomsInfo:
    """Information about mov/mp4 file based on its atoms.

    Attributes:
        moov_before_mdat (bool): 'moov' atom is before 'mdat' atom, which
            means the file was created with '-movflags faststart'.
        has_metadata_keys (bool): Metadata are stored with custom keys,
            which means the file was created with
            '-movflags use_metadata_tags'.

    """
    moov_before_mdat: bool = False
    has_metadata_keys: bool = False


def _iter_mov_atoms(
    stream: BinaryIO, start: int, end: int
) -> Iterator[tuple[bytes, int, int]]:
    """Iterate over atoms in range of mov/mp4 file.

    Only atom headers are read, the stream is moved to the end of atom
        after each yielded atom, so content of the atom can be read
        by the caller.

    Args:
        stream (BinaryIO): Opened mov/mp4 file.
        start (int): Position where first atom starts.
        end (int): Position where the parent atom (or file) ends.

    Yields:
        tuple[bytes, int, int]: Atom type, start of atom content and
            end of atom.

    """
    position = start
    while position + 8 <= end:
        stream.seek(position)
        header = stream.read(8)
        if len(header) < 8:
            return

        size = int.from_bytes(header[:4], "big")
        atom_type = header[4:]
        header_size = 8
        if size == 1:
            # 64-bit size is stored after atom type
            large_size = stream.read(8)
            if len(large_size) < 8:
                return
            size = int.from_bytes(large_size, "big")
            header_size = 16
        elif size == 0:
            # Size '0' means the atom goes to the end of parent
            size = end - position

        if size < header_size or position + size > end:
            return

        atom_end = position + size
        yield atom_type, position + header_size, atom_end
        position = atom_end


def _mov_meta_has_keys(stream: BinaryIO, start: int, end: int) -> bool:
    # ISO 'meta' atom starts with 4 bytes of version and flags, which
    #   are '0', QuickTime 'meta' atom starts directly with child atoms
    stream.seek(start)
    if stream.read(4) == b"\0\0\0\0":
        start += 4

    for atom_type, _, _ in _iter_mov_atoms(stream, start, end):
        if atom_type == b"keys":
            return True
    return False


def _mov_moov_has_metadata_keys(
    stream: BinaryIO, start: int, end: int
) -> bool:
    # Metadata with custom keys are in 'moov/udta/meta' (ffmpeg) or
    #   in 'moov/meta' (QuickTime)
    for atom_type, atom_start, atom_end in _iter_mov_atoms(
        stream, start, end
    ):
        if atom_type == b"meta":
            if _mov_meta_has_keys(stream, atom_start, atom_end):
                return True

        elif atom_type == b"udta":
            for child_type, child_start, child_end in _iter_mov_atoms(
                stream, atom_start, atom_end
            ):
                if (
                    child_type == b"meta"
                    and _mov_meta_has_keys(stream, child_start, child_end)
                ):
                    return True
    return False


def _get_mov_atoms_info(filepath: str) -> _MovAtomsInfo:
    """Get information about mov/mp4 file from its atoms.

    Only atom headers are read, except for metadata atoms in 'moov' atom.

    Args:
        filepath (str): Path to mov/mp4 file.

    Returns:
        _MovAtomsInfo: Information about the file. Default values are used
            if the file can't be read or is not a valid mov/mp4 file.

    """
    atoms_info = _MovAtomsInfo()
    try:
        with open(filepath, "rb") as stream:
            file_size = os.fstat(stream.fileno()).st_size
            mdat_found = False
            for atom_type, atom_start, atom_end in _iter_mov_atoms(
                stream, 0, file_size
            ):
                if atom_type == b"mdat":
                    mdat_found = True

                elif atom_type == b"moov":
                    atoms_info.moov_before_mdat = not mdat_found
                    atoms_info.has_metadata_keys = (
                        _mov_moov_has_metadata_keys(
                            stream, atom_start, atom_end
                        )
                    )
                    break

    except OSError:
        pass
    return atoms_info


def get_ffmpeg_codec_args(
    ffprobe_data: dict[str, Any],
    source_ffmpeg_cmd: str | None = None,
    logger: logging.Logger | logging.LoggerAdapter | None = None,
) -> list[str]:
    """Copy codec from input metadata for output.

    Args:
        ffprobe_data(dict[str, Any]): Data received from ffprobe.
        source_ffmpeg_cmd(str | None): Command that created input if
            available.
    """
    if logger is None:
        logger = Logger.get_logger(__name__)

    video_stream = None
    no_audio_stream = None
    for stream in ffprobe_data["streams"]:
        codec_type = stream["codec_type"]
        if codec_type == "video":
            video_stream = stream
            break
        elif no_audio_stream is None and codec_type != "audio":
            no_audio_stream = stream

    if video_stream is None:
        if no_audio_stream is None:
            logger.warning(
                "Couldn't find stream that is not an audio file."
            )
            return []
        logger.info(
            "Didn't find video stream. Using first non audio stream."
        )
        video_stream = no_audio_stream

    codec_name = video_stream.get("codec_name")
    # Codec "prores"
    if codec_name == "prores":
        return _ffmpeg_prores_codec_args(video_stream, source_ffmpeg_cmd)

    # Codec "h264"
    if codec_name == "h264":
        return _ffmpeg_h264_codec_args(video_stream, source_ffmpeg_cmd)

    # Coded DNxHD
    if codec_name == "dnxhd":
        return _ffmpeg_dnxhd_codec_args(video_stream, source_ffmpeg_cmd)

    # Codec "av1"
    if codec_name == "av1":
        return _ffmpeg_av1_codec_args(
            video_stream, source_ffmpeg_cmd, logger
        )

    output = []
    if codec_name:
        output.extend(["-codec:v", codec_name])

    bit_rate = video_stream.get("bit_rate")
    if bit_rate:
        output.extend(["-b:v", bit_rate])

    pix_fmt = video_stream.get("pix_fmt")
    if pix_fmt:
        output.extend(["-pix_fmt", pix_fmt])

    output.extend(["-g", "1"])

    return output


def _ffmpeg_prores_codec_args(
    stream_data: dict[str, Any], source_ffmpeg_cmd: str | None
) -> list[str]:
    output: list[str] = []

    tags = stream_data.get("tags") or {}
    encoder = tags.get("encoder") or ""
    if encoder.endswith("prores_ks"):
        codec_name = "prores_ks"

    elif encoder.endswith("prores_aw"):
        codec_name = "prores_aw"

    else:
        codec_name = "prores"

    output.extend(["-codec:v", codec_name])

    pix_fmt = stream_data.get("pix_fmt")
    if pix_fmt:
        output.extend(["-pix_fmt", pix_fmt])

    # Rest of arguments is prores_kw specific
    if codec_name == "prores_ks":
        codec_tag_to_profile_map = {
            "apco": "proxy",
            "apcs": "lt",
            "apcn": "standard",
            "apch": "hq",
            "ap4h": "4444",
            "ap4x": "4444xq"
        }
        codec_tag_str = stream_data.get("codec_tag_string")
        if codec_tag_str:
            profile = codec_tag_to_profile_map.get(codec_tag_str)
            if profile:
                output.extend(["-profile:v", profile])

    return output


def _ffmpeg_h264_codec_args(
    stream_data: dict[str, Any], source_ffmpeg_cmd: str | None
) -> list[str]:
    output = ["-codec:v", "h264"]

    # Use arguments from source if are available source arguments
    if source_ffmpeg_cmd:
        copy_args = (
            "-crf",
            "-b:v", "-vb",
            "-minrate", "-minrate:",
            "-maxrate", "-maxrate:",
            "-bufsize", "-bufsize:"
        )
        args = source_ffmpeg_cmd.split(" ")
        for idx, arg in enumerate(args):
            if arg in copy_args:
                output.extend([arg, args[idx + 1]])

    pix_fmt = stream_data.get("pix_fmt")
    if pix_fmt:
        output.extend(["-pix_fmt", pix_fmt])

    output.extend(["-g", "1"])
    return output


# Preference order of AV1 encoders, best first. ffprobe only tells us the
# codec is "av1"; which concrete encoder exists is build dependent, so the
# encoder is resolved at runtime instead of being hardcoded.
# Only software encoders are auto-selected: being listed by
# ``ffmpeg -encoders`` means an encoder was compiled in, not that the host
# can run it, so hardware encoders (av1_nvenc/av1_qsv) would fail at init
# on a machine without the matching hardware. They can be added later as an
# explicit opt-in with a runtime capability probe.
_AV1_ENCODER_PREFERENCE = (
    "libsvtav1",   # fast, good quality, the usual choice
    "libaom-av1",  # reference encoder, slower but widely available
)


def _pick_av1_encoder() -> str:
    """Return the best available AV1 encoder for this FFmpeg build.

    Falls back to the bare ``av1`` codec (FFmpeg picks its own default)
    if none of the preferred encoders are compiled in.
    """
    available = get_ffmpeg_available_encoders()
    for encoder in _AV1_ENCODER_PREFERENCE:
        if encoder in available:
            return encoder
    return "av1"


def _default_av1_crf(stream_data: dict[str, Any]) -> str:
    """Pick a default CRF from the input resolution.

    CRF is not stored in the source file and cannot be read back, so the
    only input-derived signal is resolution. Larger frames tolerate a
    slightly higher CRF for similar perceived quality.
    """
    try:
        width = int(stream_data.get("width") or 0)
    except (TypeError, ValueError):
        width = 0
    if width >= 3840:
        return "32"
    return "30"


def _ffmpeg_av1_codec_args(
    stream_data: dict[str, Any],
    source_ffmpeg_cmd: str | None,
    logger: logging.Logger | logging.LoggerAdapter | None = None,
) -> list[str]:
    if logger is None:
        logger = logging.getLogger(__name__)

    encoder = _pick_av1_encoder()
    logger.debug("Using '%s' as AV1 output encoder.", encoder)
    output = ["-codec:v", encoder]

    # '-crf' is understood by libsvtav1 and libaom-av1; '-preset' and
    # '-svtav1-params' only by libsvtav1.
    uses_crf = encoder in ("libsvtav1", "libaom-av1")
    uses_preset = encoder == "libsvtav1"

    # Copy only explicit quality args a studio set in ExtractReview output
    # args. Rate-control args ('-b:v'/'-maxrate'/'-bufsize') are
    # intentionally NOT copied: every output frame is a keyframe, so a cap
    # meant for a long-GOP encode destroys quality.
    copied: set[str] = set()
    if source_ffmpeg_cmd:
        copy_args: list[str] = []
        if uses_crf:
            copy_args.append("-crf")
        if uses_preset:
            copy_args.extend(["-preset", "-svtav1-params"])
        if copy_args:
            args = source_ffmpeg_cmd.split(" ")
            for idx, arg in enumerate(args):
                if arg in copy_args:
                    output.extend([arg, args[idx + 1]])
                    copied.add(arg.lstrip("-"))

    # Defaults when the studio did not set them, driven by CRF.
    if uses_preset and "preset" not in copied:
        output.extend(["-preset", "8"])

    if uses_crf and "crf" not in copied:
        output.extend(["-crf", _default_av1_crf(stream_data)])

    pix_fmt = stream_data.get("pix_fmt")
    if pix_fmt:
        output.extend(["-pix_fmt", pix_fmt])

    # Make every frame a keyframe for frame-accurate scrubbing in AYON web.
    if encoder == "libaom-av1":
        # libaom's all-intra mode already makes every frame a keyframe;
        # it is far faster than '-g 1' with a normal GOP setup (which can
        # also crash newer libaom builds on longer clips).
        output.extend(
            ["-usage", "allintra", "-cpu-used", "6", "-row-mt", "1"]
        )
    else:
        output.extend(["-g", "1"])

    return output


_DNXHD_VALID_BITRATES = {
    (1920, 1080, False, "yuv422p10le"): (175, 185, 365, 440),
    (1920, 1080, False, "yuv422p"): (
        36, 45, 75, 90, 115, 120, 145, 175, 185, 220, 240, 290, 365, 440
    ),
    (1920, 1080, True, "yuv422p10le"): (185, 220),
    (1920, 1080, True, "yuv422p"): (120, 145, 185, 220),
    (1280, 720, False, "yuv422p10le"): (90, 180, 220),
    (1280, 720, False, "yuv422p"): (60, 75, 90, 110, 120, 145, 180, 220),
    (960, 720, False, "yuv422p"): (42, 60, 75, 115),
    (1440, 1080, False, "yuv422p"): (63, 84, 100, 110),
    (1440, 1080, True, "yuv422p"): (80, 90, 100, 110, 120, 145),
}


def _find_closest_dnxhd_bitrate(
    src_bit_rate: str,
    width: int,
    height: int,
    interlaced: bool,
    pix_fmt: str,
) -> str:
    """Return the nearest valid DNxHD bitrate (in bits/sec) to src_bit_rate.

    Falls back to returning src_bit_rate unmodified if no matching
    resolution/pix_fmt entry is found in the table (encoder will then
    raise its own error, same as before this fix).
    """
    key = (width, height, interlaced, pix_fmt)
    valid_mbps = _DNXHD_VALID_BITRATES.get(key)
    if not valid_mbps:
        return src_bit_rate

    try:
        src_mbps = float(src_bit_rate) / 1_000_000
    except (TypeError, ValueError):
        return src_bit_rate

    closest_mbps = min(valid_mbps, key=lambda v: abs(v - src_mbps))
    return str(int(closest_mbps * 1_000_000))


def _ffmpeg_dnxhd_codec_args(
    stream_data: dict[str, Any], source_ffmpeg_cmd: str | None
) -> list[str]:
    output = ["-codec:v", "dnxhd"]

    # Use source profile (profiles in metadata are not usable in args directly)
    profile = stream_data.get("profile") or ""
    # Lower profile and replace space with underscore
    cleaned_profile = profile.lower().replace(" ", "_")

    # TODO validate this statement
    # Looks like using 'dnxhd' profile must have set bit rate and in that case
    #   should be used bitrate from source.
    # - related attributes 'bit_rate_defined', 'bit_rate_must_be_defined'
    bit_rate_must_be_defined = True
    dnx_profiles = {
        "dnxhd",
        "dnxhr_lb",
        "dnxhr_sq",
        "dnxhr_hq",
        "dnxhr_hqx",
        "dnxhr_444",
    }
    if cleaned_profile in dnx_profiles:
        if cleaned_profile != "dnxhd":
            bit_rate_must_be_defined = False
        output.extend(["-profile:v", cleaned_profile])

    pix_fmt = stream_data.get("pix_fmt")
    if pix_fmt:
        output.extend(["-pix_fmt", pix_fmt])

    # Use arguments from source if are available source arguments
    bit_rate_defined = False
    if source_ffmpeg_cmd:
        # Define bitrate arguments
        bit_rate_args = ("-b:v", "-vb",)
        # Separate the two variables in case something else should be copied
        #   from source command
        copy_args: list[str] = []
        copy_args.extend(bit_rate_args)

        args = source_ffmpeg_cmd.split(" ")
        for idx, arg in enumerate(args):
            if arg in copy_args:
                if arg in bit_rate_args:
                    bit_rate_defined = True
                output.extend([arg, args[idx + 1]])

    # Add bitrate if needed
    src_bit_rate = stream_data.get("bit_rate")
    width = stream_data.get("width")
    height = stream_data.get("height")
    if (
        bit_rate_must_be_defined
        and not bit_rate_defined
        and all((pix_fmt, src_bit_rate, width, height))
    ):
        field_order = stream_data.get("field_order", "progressive")
        interlaced = field_order not in ("progressive", "unknown", "")
        fixed_bit_rate = _find_closest_dnxhd_bitrate(
            src_bit_rate, width, height, interlaced, pix_fmt
        )
        output.extend(["-b:v", fixed_bit_rate])

    output.extend(["-g", "1"])
    return output


def convert_ffprobe_fps_value(str_value: str) -> str:
    """Returns (str) value of fps from ffprobe frame format (120/1)"""
    if str_value == "0/0":
        print("WARNING: Source has \"r_frame_rate\" value set to \"0/0\".")
        return "Unknown"

    items = str_value.split("/")
    if len(items) == 1:
        fps = float(items[0])

    elif len(items) == 2:
        fps = float(items[0]) / float(items[1])

    # Check if fps is integer or float number
    if int(fps) == fps:
        fps = int(fps)

    return str(fps)


def convert_ffprobe_fps_to_float(value: str) -> float:
    """Convert string value of frame rate to float.

    Copy of 'convert_ffprobe_fps_value' which raises exceptions on invalid
    value, does not convert value to string and does not return "Unknown"
    string.

    Args:
        value (str): Value to be converted.

    Returns:
        float: Converted frame rate in float. If divisor in value is '0' then
            '0.0' is returned.

    Raises:
        ValueError: Passed value is invalid for conversion.
    """

    if not value:
        raise ValueError("Got empty value.")

    items = value.split("/")
    if len(items) == 1:
        return float(items[0])

    if len(items) > 2:
        raise ValueError((
            "FPS expression contains multiple dividers \"{}\"."
        ).format(value))

    dividend = float(items.pop(0))
    divisor = float(items.pop(0))
    if divisor == 0.0:
        return 0.0
    return dividend / divisor


# --- Deprecated functions ---
@deprecated("oiio_color_convert")
def convert_colorspace(
    input_path: str,
    output_path: str,
    config_path: str,
    source_colorspace: str,
    target_colorspace: str | None = None,
    view: str | None = None,
    display: str | None = None,
    additional_command_args: list[str] | None = None,
    logger: logging.Logger | logging.LoggerAdapter | None = None,
) -> None:
    """DEPRECATED function use `oiio_color_convert` instead

    Args:
        input_path (str): Path to input file that should be converted.
        output_path (str): Path to output file where result will be stored.
        config_path (str): Path to OCIO config file.
        source_colorspace (str): OCIO valid color space of source files.
        target_colorspace (str | None): OCIO valid target color space.
            If filled, 'view' and 'display' must be empty.
        view (str | None): Name for target viewer space (OCIO valid).
            Both 'view' and 'display' must be filled
            (if not 'target_colorspace').
        display (str | None): Name for target display-referred
            reference space. Both 'view' and 'display' must be filled
            (if not 'target_colorspace').
        additional_command_args (list[str] | None): Additional arguments
            for oiiotool (like binary depth for .dpx).
        logger (logging.Logger | logging.LoggerAdapter | None): Logger used for
            logging.

    Returns:
        None: Function returns None.

    Raises:
        ValueError: If parameters are misconfigured.
    """
    return oiio_color_convert(
        input_path,
        output_path,
        config_path,
        source_colorspace,
        target_colorspace=target_colorspace,
        target_display=display,
        target_view=view,
        additional_command_args=additional_command_args,
        logger=logger,
    )


def oiio_color_convert(
    input_path: str,
    output_path: str,
    config_path: str,
    source_colorspace: str | None,
    source_display: str | None = None,
    source_view: str | None = None,
    target_colorspace: str | None = None,
    target_display: str | None = None,
    target_view: str | None = None,
    additional_command_args: list[str] | None = None,
    frames: str | None = None,
    frame_padding: int | None = None,
    parallel_frames: bool = False,
    logger: logging.Logger | logging.LoggerAdapter | None = None,
    *,
    review_layers: list[str] | None = None,
) -> None:
    """Transcode source file to other with colormanagement.

    Oiiotool also support additional arguments for transcoding.
    For more information, see the official documentation:
    https://openimageio.readthedocs.io/en/latest/oiiotool.html

    Args:
        input_path (str): Path that should be converted. It is expected that
            contains single file or image sequence of same type
            (sequence in format 'file.FRAMESTART-FRAMEEND#.ext', see oiio docs,
            eg `big.1-3#.tif` or `big.1-3%d.ext` with `frames` argument)
        output_path (str): Path to output filename.
            (must follow format of 'input_path', eg. single file or
             sequence in 'file.FRAMESTART-FRAMEEND#.ext', `output.1-3#.tif`)
        config_path (str): path to OCIO config file
        source_colorspace (str | None): ocio valid color space of source
            files. Required unless source_display and source_view are set.
        source_display (str | None): name for source display-referred
            reference space (ocio valid). If provided, source_view must also be
            provided, and source_colorspace will be ignored
        source_view (str | None): name for source viewer space (ocio valid)
            If provided, source_display must also be provided, and
            source_colorspace will be ignored
        target_colorspace (str | None): ocio valid target color space
                    if filled, 'view' and 'display' must be empty
        target_display (str | None): name for target display-referred
            reference space (ocio valid) both 'view' and 'display' must be
            filled (if 'target_colorspace')
        target_view (str | None): name for target viewer space (ocio valid)
            both 'view' and 'display' must be filled (if 'target_colorspace')
        additional_command_args (list[str] | None): arguments for oiiotool
            (like binary
            depth for .dpx)
        frames (str | None): Complex frame range to process. This requires
            input path and output path to use frame token placeholder like
            `#` or `%d`, e.g. file.#.exr
        frame_padding (int | None): Frame padding to use for the input and
            output when using a sequence filepath.
        parallel_frames (bool): If True, process frames in parallel inside
            the `oiiotool` process. Only supported in OIIO 2.5.20.0+.
        logger (logging.Logger | logging.LoggerAdapter | None): Logger used for
            logging.
        review_layers (list[str] | None): List of reviewable layers.
    Raises:
        ValueError: if misconfigured

    """
    if logger is None:
        logger = Logger.get_logger(__name__)

    # Get oiioinfo only from first image, otherwise file can't be found
    first_input_path = input_path
    if frames:
        match = re.search(r"\d+", frames)
        first_frame = match.group() if match else "0"
        first_frame = first_frame.zfill(frame_padding or 0)
        for token in ["#", "%d"]:
            first_input_path = first_input_path.replace(token, first_frame)

    input_info = get_oiio_info_for_input(
        first_input_path,
        verbose=False,
        logger=logger,
    )

    # Collect channels to export
    input_arg, channels_arg = get_oiio_input_and_channel_args(
        input_info, review_layers=review_layers
    )

    # Prepare subprocess arguments
    oiio_cmd = get_oiio_tool_args(
        "oiiotool",
        # Don't add any additional attributes
        "--nosoftwareattrib",
        "--colorconfig", config_path
    )

    if frames:
        # If `frames` is specified, then process the input and output
        # as if it's a sequence of frames (must contain `%04d` as frame
        # token placeholder in filepaths)
        oiio_cmd.extend([
            "--frames", frames,
        ])

    if frame_padding:
        oiio_cmd.extend([
            "--framepadding", str(frame_padding),
        ])

    if parallel_frames:
        oiio_cmd.append("--parallel-frames")

    oiio_cmd.extend([
        input_arg, input_path,
        # Tell oiiotool which channels should be put to top stack
        #   (and output)
        "--ch", channels_arg
    ])

    # Validate input parameters
    if target_colorspace and target_view and target_display:
        raise ValueError(
            "Colorspace and both view and display cannot be set together."
            "Choose colorspace or screen and display"
        )

    if not target_colorspace and not target_view and not target_display:
        raise ValueError(
            "Both view and display must be set if target_colorspace is not "
            "provided."
        )

    if (
        (source_view and not source_display)
        or (source_display and not source_view)
    ):
        raise ValueError(
            "Both source_view and source_display must be provided if using "
            "display/view inputs."
        )

    if source_view and source_display and source_colorspace:
        logger.warning(
            "Both source display/view and source_colorspace provided. "
            "Using source display/view pair and ignoring source_colorspace."
        )

    if additional_command_args:
        oiio_cmd.extend(additional_command_args)

    # Handle the different conversion cases
    # Source view and display are known
    if source_view and source_display:
        if target_colorspace:
            # Invert the source display/view directly into the target
            # colorspace as a single OCIO operation. Under the hood this
            # still goes through the OCIO config's reference space without us
            # having to name that intermediate space ourselves, so that OCIO
            # picks the right one - avoiding hue shifts, etc.
            # The colorspace name is quoted because oiiotool splits
            # modifiers on ':', so a name containing ':' would otherwise
            # be cut off and resolve to the wrong colorspace.
            oiio_cmd.extend([
                f'--ociodisplay:from="{target_colorspace}"'
                ":inverse=1:subimages=0",
                source_display,
                source_view,
            ])
        elif source_display != target_display or source_view != target_view:
            # Perform source to target display/view conversion
            oiio_cmd.extend([
                "--ociodisplay:inverse=1:subimages=0",
                source_display,
                source_view,
            ])
            oiio_cmd.extend([
                "--ociodisplay:subimages=0",
                target_display,
                target_view,
            ])
        else:
            logger.debug(
                "Source and target display/view pairs are identical."
                " No color conversion needed."
            )

    elif target_colorspace:
        # Standard color space to color space conversion
        oiio_cmd.extend([
            "--colorconvert:subimages=0",
            source_colorspace,
            target_colorspace,
        ])
    else:
        # Standard conversion from colorspace to display/view
        oiio_cmd.extend([
            "--iscolorspace",
            source_colorspace,
            "--ociodisplay:subimages=0",
            target_display,
            target_view,
        ])

    oiio_cmd.extend(["-o", output_path])

    logger.debug("Conversion command: {}".format(" ".join(oiio_cmd)))
    run_subprocess(oiio_cmd, logger=logger)


def get_rescaled_command_arguments(
    application: str,
    input_path: str,
    target_width: int,
    target_height: int,
    *,
    target_par: float | None = None,
    bg_color: Sequence[float] | None = None,
    review_layers: list[str] | None = None,
    log: logging.Logger | logging.LoggerAdapter | None = None,
) -> list[str]:
    """Get command arguments for rescaling input to target size.

    Args:
        application (str): Application for which command should be created.
            Currently supported are "ffmpeg" and "oiiotool".
        input_path (str): Path to input file.
        target_width (int): Width of target.
        target_height (int): Height of target.
        target_par (float | None): Pixel aspect ratio of target.
        bg_color (Sequence[float] | None): 8bit int values
            for RGB of background color in range 0 - 255 and alpha.
        log (logging.Logger | logging.LoggerAdapter | None): Logger used for
            logging.
        review_layers (list[str] | None): List of reviewable layers.

    Returns:
        list[str]: List of command arguments.
    """
    command_args: list[str] = []
    target_par = target_par or 1.0
    input_par = 1.0

    input_height, input_width, stream_input_par = _get_image_dimensions(
        application, input_path, log)
    if stream_input_par:
        input_par = (
            float(stream_input_par.split(":")[0])
            / float(stream_input_par.split(":")[1])
        )
    # recalculating input and target width
    input_width = int(input_width * input_par)
    target_width = int(target_width * target_par)

    # calculate aspect ratios
    target_aspect = float(target_width) / target_height
    input_aspect = float(input_width) / input_height

    # calculate scale size
    scale_size = float(input_width) / target_width
    if input_aspect < target_aspect:
        scale_size = float(input_height) / target_height

    # calculate rescaled width and height
    rescaled_width = int(input_width / scale_size)
    rescaled_height = int(input_height / scale_size)

    # calculate width and height shift
    rescaled_width_shift = int((target_width - rescaled_width) / 2)
    rescaled_height_shift = int((target_height - rescaled_height) / 2)

    if application == "ffmpeg":
        # create scale command
        scale = "scale={0}:{1}".format(input_width, input_height)
        pad = "pad={0}:{1}:({2}-iw)/2:({3}-ih)/2".format(
            target_width,
            target_height,
            target_width,
            target_height
        )
        if input_width > target_width or input_height > target_height:
            scale = "scale={0}:{1}".format(rescaled_width, rescaled_height)
            pad = "pad={0}:{1}:{2}:{3}".format(
                target_width,
                target_height,
                rescaled_width_shift,
                rescaled_height_shift
            )

        if bg_color:
            color = convert_color_values(application, bg_color)
            pad += ":{0}".format(color)
        command_args.extend(["-vf", "{0},{1}".format(scale, pad)])

    elif application == "oiiotool":
        input_info = get_oiio_info_for_input(
            input_path,
            verbose=False,
            logger=log,
        )
        # Collect channels to export
        _, channels_arg = get_oiio_input_and_channel_args(
            input_info, alpha_default=1.0, review_layers=review_layers
        )

        command_args.extend([
            # Tell oiiotool which channels should be put to top stack
            #   (and output)
            "--ch", channels_arg,
            # Use first subimage
            "--subimage", "0"
        ])

        if input_par != 1.0:
            command_args.extend(["--pixelaspect", "1"])

        width_shift = int((target_width - input_width) / 2)
        height_shift = int((target_height - input_height) / 2)

        # default resample is not scaling source image
        resample = [
            "--resize",
            "{0}x{1}".format(input_width, input_height),
            "--origin",
            "+{0}+{1}".format(width_shift, height_shift),
        ]
        # scaled source image to target size
        if input_width > target_width or input_height > target_height:
            # form resample command
            resample = [
                "--resize:filter=lanczos3",
                "{0}x{1}".format(rescaled_width, rescaled_height),
                "--origin",
                "+{0}+{1}".format(rescaled_width_shift, rescaled_height_shift),
            ]
        command_args.extend(resample)

        fullsize = [
            "--fullsize",
            "{0}x{1}".format(target_width, target_height)
        ]
        if bg_color:
            color = convert_color_values(application, bg_color)

            fullsize.extend([
                "--pattern",
                "constant:color={0}".format(color),
                "{0}x{1}".format(target_width, target_height),
                "4",  # 4 channels
                "--over"
            ])
        command_args.extend(fullsize)

    else:
        raise ValueError(
            "\"application\" input argument should "
            "be either \"ffmpeg\" or \"oiiotool\""
        )

    return command_args


def _get_image_dimensions(
    application: str, input_path: str,
    log: logging.Logger | logging.LoggerAdapter | None,
) -> tuple[int, int, str | None]:
    """Uses 'ffprobe' first and then 'oiiotool' if available to get dim.

    Args:
        application (str): "oiiotool"|"ffmpeg"
        input_path (str): path to image file
        log (logging.Logger | logging.LoggerAdapter | None): Logger used for
            logging.
    Returns:
        tuple[int, int, str | None]: (height, width, sample_aspect_ratio)
    Raises:
        RuntimeError if image dimensions couldn't be parsed out.
    """
    # ffmpeg command
    input_file_metadata = get_ffprobe_data(input_path, logger=log)
    input_width = input_height = 0
    stream: dict[str, Any] = next(
        (
            s for s in input_file_metadata["streams"]
            if s.get("codec_type") == "video"
        ),
        {}
    )
    if stream:
        input_width = int(stream["width"])
        input_height = int(stream["height"])

    # fallback for weird files with width=0, height=0
    if (input_width == 0 or input_height == 0) and application == "oiiotool":
        # Load info about file from oiio tool
        input_info = get_oiio_info_for_input(
            input_path,
            verbose=False,
            logger=log,
        )
        if input_info:
            input_width = int(input_info["width"])
            input_height = int(input_info["height"])

    if input_width == 0 or input_height == 0:
        raise RuntimeError("Couldn't read {} either "
                           "with ffprobe or oiiotool".format(input_path))

    stream_input_par = stream.get("sample_aspect_ratio")
    return input_height, input_width, stream_input_par


def convert_color_values(
    application: str, color_value: Sequence[float]
) -> str:
    """Get color mapping for ffmpeg and oiiotool.

    Args:
        application (str): Application for which command should be created.
        color_value (Sequence[float]): RGBA values, 8bit int values
            for RGB and float alpha.

    Returns:
        str: ffmpeg returns hex string, oiiotool is string with floats.

    """
    red, green, blue, alpha = color_value

    if application == "ffmpeg":
        return "{0:0>2X}{1:0>2X}{2:0>2X}@{3}".format(
            red, green, blue, alpha
        )
    elif application == "oiiotool":
        red = float(red / 255)
        green = float(green / 255)
        blue = float(blue / 255)

        return "{0:.3f},{1:.3f},{2:.3f},{3:.3f}".format(
            red, green, blue, alpha)
    else:
        raise ValueError(
            "\"application\" input argument should "
            "be either \"ffmpeg\" or \"oiiotool\""
        )


def get_oiio_input_and_channel_args(
    oiio_input_info: dict[str, Any],
    alpha_default: float | None = None,
    *,
    review_layers: list[str] | None = None,
) -> tuple[str, str]:
    """Get input and channel arguments for oiiotool.
    Args:
        oiio_input_info (dict[str, Any]): Information about input from
            oiio tool.
            Should be output of function 'get_oiio_info_for_input' (can be
            called with 'verbose=False').
        alpha_default (float | None): Default value for alpha channel.
        review_layers (list[str] | None, optional): List of reviewable
            layers.

    Returns:
        tuple[str, str]: Tuple of input and channel arguments.

    """
    channel_names = oiio_input_info["channelnames"]
    review_channels = get_convert_rgb_channels(
        channel_names,
        review_layers=review_layers
    )

    if review_channels is None:
        raise MissingRGBAChannelsError(
            "Couldn't find channels that can be used for conversion "
            f"among channels: {channel_names}."
        )

    red, green, blue, alpha = review_channels
    input_channels = [red, green, blue]

    channels_arg = "R={0},G={1},B={2}".format(red, green, blue)
    if alpha is not None:
        channels_arg += ",A={}".format(alpha)
        input_channels.append(alpha)
    elif alpha_default:
        channels_arg += ",A={}".format(float(alpha_default))
        input_channels.append("A")

    # Make sure channels are unique, but preserve order to avoid oiiotool crash
    input_channels_str = ",".join(list(dict.fromkeys(input_channels)))

    subimages = oiio_input_info.get("subimages")
    input_arg = "-i"
    if subimages is None or subimages == 1:
        # Tell oiiotool which channels should be loaded
        # - other channels are not loaded to memory so helps to avoid memory
        #       leak issues
        # - this option is crashing if used on multipart exrs
        input_arg += ":ch={}".format(input_channels_str)

    return input_arg, channels_arg


def _get_media_mime_type_from_ftyp(content: bytes) -> str | None:
    if content[8:10] == b"qt":
        return "video/quicktime"

    if content[8:12] == b"isom":
        return "video/mp4"
    if content[8:12] in (b"M4V\x20", b"mp42"):
        return "video/mp4v"
    # (
    #     b"avc1", b"iso2", b"isom", b"mmp4", b"mp41", b"mp71",
    #     b"msnv", b"ndas", b"ndsc", b"ndsh", b"ndsm", b"ndsp", b"ndss",
    #     b"ndxc", b"ndxh", b"ndxm", b"ndxp", b"ndxs"
    # )
    return None


def get_media_mime_type(filepath: str) -> str | None:
    """Determine Mime-Type of a file.

    Args:
        filepath (str): Path to file.

    Returns:
        str | None: Mime type or None if is unknown mime type.

    """
    # The implementation is identical or better with ayon_api >=1.1.0,
    #   which is used in AYON launcher >=1.3.0.
    # NOTE Remove safe import when AYON launcher >=1.2.0.
    try:
        from ayon_api.utils import (
            get_media_mime_type_for_content as _ayon_api_func
        )
    except ImportError:
        _ayon_api_func = None

    if not filepath or not os.path.exists(filepath):
        return None

    with open(filepath, "rb") as stream:
        content = stream.read()

    if _ayon_api_func is not None:
        mime_type = _ayon_api_func(content)
        if mime_type is not None:
            return mime_type

    content_len = len(content)
    # Pre-validation (largest definition check)
    # - hopefully there cannot be media defined in less than 12 bytes
    if content_len < 12:
        return None

    # FTYP
    if content[4:8] == b"ftyp":
        return _get_media_mime_type_from_ftyp(content)

    # BMP
    if content[0:2] == b"BM":
        return "image/bmp"

    # Tiff
    if content[0:2] in (b"MM", b"II"):
        return "tiff"

    # PNG
    if content[0:4] == b"\211PNG":
        return "image/png"

    # SVG
    if b'xmlns="http://www.w3.org/2000/svg"' in content:
        return "image/svg+xml"

    # JPEG
    # - [0:2] is constant b"\xff\xd8"
    #   (ref. https://www.file-recovery.com/jpg-signature-format.htm)
    # - [2:4] Marker identifier b"\xff{?}"
    #   (ref. https://www.disktuna.com/list-of-jpeg-markers/)
    # NOTE: File ends with b"\xff\xd9"
    if content[0:3] == b"\xff\xd8\xff":
        return "image/jpeg"

    # Webp
    if content[0:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"

    # Gif
    if content[0:6] in (b"GIF87a", b"GIF89a"):
        return "gif"

    # Adobe PhotoShop file (8B > Adobe, PS > PhotoShop)
    if content[0:4] == b"8BPS":
        return "image/vnd.adobe.photoshop"

    # Windows ICO > this might be wild guess as multiple files can start
    #   with this header
    if content[0:4] == b"\x00\x00\x01\x00":
        return "image/x-icon"
    return None
