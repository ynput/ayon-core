"""Temporary files of the ocio wrapper subprocess."""
from __future__ import annotations

import json
import os
from unittest import mock

from ayon_core.pipeline import colorspace


def test_wrapped_subprocess_removes_temp_json():
    """Temporary json of the ocio wrapper subprocess must be removed."""
    created = []

    def _fake_run(*args, **kwargs):
        output_path = args[args.index("--output_path") + 1]
        created.append(output_path)
        with open(output_path, "w") as stream:
            json.dump({"major": 2, "minor": 1}, stream)
        return ""

    with mock.patch.object(
        colorspace, "run_ayon_launcher_process", _fake_run
    ):
        result = colorspace._get_wrapped_with_subprocess(
            "get_config_version_data", config_path="config.ocio"
        )

    assert result == {"major": 2, "minor": 1}
    assert created
    leftovers = [path for path in created if os.path.exists(path)]
    for path in leftovers:
        os.remove(path)
    assert not leftovers, f"Temp json files left behind: {leftovers}"
