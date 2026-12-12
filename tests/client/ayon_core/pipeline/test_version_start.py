"""Tests for 'get_versioning_start' backwards compatibility."""
from ayon_core.pipeline.version_start import get_versioning_start

PROJECT_SETTINGS = {
    "core": {
        "version_start_category": {
            "profiles": [{
                "host_names": [],
                "product_base_types": [],
                "product_names": [],
                "task_names": [],
                "task_types": [],
                "version_start": 0,
            }],
        },
    },
}


def test_project_settings_as_positional_argument():
    """Old signature passed 'project_settings' as 7th positional argument."""
    version = get_versioning_start(
        "project",
        "maya",
        "comp",
        "Compositing",
        "render",
        "renderMain",
        PROJECT_SETTINGS,
    )
    assert version == 0
