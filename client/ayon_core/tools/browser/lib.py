"""Browser helpers that do not require Qt.

Functions can be used in a host process that has no Qt bindings, e.g. to
decide which tool is shown in an external UI process.
"""
from __future__ import annotations

import ayon_api

from ayon_core.lib import Logger, env_value_to_bool

from .server_capabilities import (
    BROWSER_MINIMUM_SERVER_VERSION,
    server_supports_browser,
)


def use_legacy_loader() -> bool:
    """Check if legacy loader should be used.

    The legacy loader is always used on AYON servers too old for the
    Browser, whatever the environment variable or settings say.

    Returns:
        bool: True if legacy loader should be used, False otherwise.
    """
    # TODO: Backwards compatibility for AYON server < 1.15.0.
    #   Remove this once 1.15.0 is the minimum supported server.
    if not server_supports_browser():
        Logger.get_logger(__name__).warning(
            "The Browser requires AYON server %s or newer, this server"
            " is %s. Using the legacy Loader instead.",
            ".".join(str(part) for part in BROWSER_MINIMUM_SERVER_VERSION),
            ayon_api.get_server_version(),
        )
        return True

    use_legacy = env_value_to_bool(
        "AYON_USE_LEGACY_LOADER",
        default=None,
    )
    if use_legacy is not None:
        return use_legacy

    from ayon_core.pipeline import get_current_project_name
    from ayon_core.settings import (
        get_project_settings,
        get_studio_settings,
    )

    project_name = get_current_project_name()
    if project_name:
        settings = get_project_settings(project_name)
    else:
        settings = get_studio_settings()
    return settings["core"]["tools"]["loader"].get(
        "use_legacy_loader", False
    )
