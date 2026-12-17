import pytest
import logging
from pathlib import Path
from ayon_core.lib import (
    ToolNotFoundError,
    get_ffmpeg_tool_args,
    is_oiio_supported,
)
from ayon_core.plugins.loader.export_otio import get_image_info_metadata

logger = logging.getLogger('test_transcoding')

RESOURCES_DIR = Path(__file__).parent / "resources"


def _is_ffprobe_available():
    try:
        get_ffmpeg_tool_args("ffprobe")
    except ToolNotFoundError:
        return False
    return True


# Timecode of image files is read only by oiiotool.
requires_oiio = pytest.mark.skipif(
    not is_oiio_supported(), reason="oiiotool is not available"
)
requires_ffprobe = pytest.mark.skipif(
    not _is_ffprobe_available(), reason="ffprobe is not available"
)


@pytest.mark.parametrize(
    "resource_path, metadata, expected, test_id",
    [
        pytest.param(
            RESOURCES_DIR / "a01vfxd_sh010_plateP01_v002.1013.exr",
            ["timecode", "framerate"],
            {"timecode": "01:00:06:03", "framerate": 23.976023976023978},
            "test_01",
            marks=requires_oiio,
        ),
        pytest.param(
            RESOURCES_DIR / "a01vfxd_sh010_plateP01_v002.1013.exr",
            ["timecode", "width", "height", "duration"],
            {"timecode": "01:00:06:03", "width": 1920, "height": 1080},
            "test_02",
            marks=requires_oiio,
        ),
        pytest.param(
            RESOURCES_DIR / "a01vfxd_sh010_plateP01_v002.mov",
            ["width", "height", "duration"],
            {"width": 1920, "height": 1080, "duration": "0.041708"},
            "test_03",
            marks=requires_ffprobe,
        ),
    ],
)
def test_get_image_info_metadata_happy_path(
    resource_path, metadata, expected, test_id
):
    path_to_file = resource_path.as_posix()

    returned_data = get_image_info_metadata(path_to_file, metadata, logger)
    logger.info(f"Returned data: {returned_data}")

    assert returned_data == expected
