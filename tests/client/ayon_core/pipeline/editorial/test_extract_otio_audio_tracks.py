import opentimelineio as otio
import pyblish.api  # noqa: F401
import pytest

from ayon_core.plugins.publish import extract_otio_audio_tracks


NTSC_RATE = 24000 / 1001
NTSC_RATE_FLOAT32 = 23.976024627685547


@pytest.mark.parametrize(
    "clip_rate, media_rate",
    [
        (NTSC_RATE, NTSC_RATE_FLOAT32),
        (NTSC_RATE_FLOAT32, NTSC_RATE),
    ],
)
def test_audio_start_with_ntsc_rate_mismatch(clip_rate, media_rate):
    """Media at 01:00:00:00 with a float32 NTSC rate must start at 0 sec."""
    media_reference = otio.schema.ExternalReference(
        target_url="/path/to/sq001.mov",
        available_range=otio.opentime.TimeRange(
            otio.opentime.RationalTime(86400, media_rate),
            otio.opentime.RationalTime(216, media_rate),
        ),
    )
    clip = otio.schema.Clip(
        name="sq001",
        media_reference=media_reference,
        source_range=otio.opentime.TimeRange(
            otio.opentime.RationalTime(86400, clip_rate),
            otio.opentime.RationalTime(216, clip_rate),
        ),
    )
    track = otio.schema.Track(kind=otio.schema.TrackKind.Audio)
    track.append(clip)
    timeline = otio.schema.Timeline()
    timeline.tracks.append(track)

    plugin = extract_otio_audio_tracks.ExtractOtioAudioTracks()
    audio_inputs = plugin.get_audio_track_items(timeline)

    assert len(audio_inputs) == 1
    assert audio_inputs[0]["startSec"] == 0.0
