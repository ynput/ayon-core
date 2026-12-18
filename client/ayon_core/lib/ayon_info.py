from __future__ import annotations

import os
import sys
import json
import datetime
import platform
import getpass
import socket
from typing import Any

from .execute import get_ayon_launcher_args
from .local_settings import get_local_site_id


def get_ayon_launcher_version() -> str | None:
    """Get AYON launcher version.

    Returns:
        str | None: Version string.

    """
    version_filepath = os.path.join(os.environ["AYON_ROOT"], "version.py")
    if not os.path.exists(version_filepath):
        return None
    content: dict[str, Any] = {}
    with open(version_filepath, "r") as stream:
        exec(stream.read(), content)
    return content["__version__"]


def is_in_ayon_launcher_process() -> bool:
    """Determine if current process is running from AYON launcher.

    Returns:
        bool: True if running from AYON launcher.

    """
    ayon_executable_path = os.path.normpath(os.environ["AYON_EXECUTABLE"])
    executable_path = os.path.normpath(sys.executable)
    return ayon_executable_path == executable_path


def is_running_from_build() -> bool:
    """Determine if current process is running from build or code.

    Returns:
        bool: True if running from build.

    """
    executable_path = os.environ["AYON_EXECUTABLE"]
    executable_filename = os.path.basename(executable_path)
    if "python" in executable_filename.lower():
        return False
    return True


def is_using_ayon_console() -> bool:
    """AYON launcher console executable is used.

    This function make sense only on Windows platform. For other platforms
    always returns True. True is also returned if process is running from
    code.

    AYON launcher on windows has 2 executable files. First 'ayon_console.exe'
    works as 'python.exe' executable, the second 'ayon.exe' works as
    'pythonw.exe' executable. The difference is way how stdout/stderr is
    handled (especially when calling subprocess).

    Returns:
        bool: True if console executable is used.

    """
    if (
        platform.system().lower() != "windows"
        or is_running_from_build()
    ):
        return True
    executable_path = os.environ["AYON_EXECUTABLE"]
    executable_filename = os.path.basename(executable_path)
    return "ayon_console" in executable_filename


def is_headless_mode_enabled() -> bool:
    return os.getenv("AYON_HEADLESS_MODE") == "1"


def is_staging_enabled() -> bool:
    return os.getenv("AYON_USE_STAGING") == "1"


def is_in_tests() -> bool:
    """Process is running in automatic tests mode.

    Returns:
        bool: True if running in tests.

    """
    return os.environ.get("AYON_IN_TESTS") == "1"


def is_dev_mode_enabled() -> bool:
    """Dev mode is enabled in AYON.

    Returns:
        bool: True if dev mode is enabled.
    """

    return os.getenv("AYON_USE_DEV") == "1"


def get_settings_variant() -> str:
    """Get AYON settings variant.

    Returns:
        str: Settings variant.

    """
    if is_dev_mode_enabled():
        return os.environ["AYON_BUNDLE_NAME"]

    if is_staging_enabled():
        return "staging"

    return "production"


def get_ayon_info() -> dict[str, Any]:
    executable_args = get_ayon_launcher_args()
    if is_running_from_build():
        version_type = "build"
    else:
        version_type = "code"
    return {
        "ayon_launcher_version": get_ayon_launcher_version(),
        "version_type": version_type,
        "executable": executable_args[-1],
        "ayon_root": os.environ["AYON_ROOT"],
        "server_url": os.environ["AYON_SERVER_URL"]
    }


def get_workstation_info() -> dict[str, str]:
    """Basic information about workstation."""
    host_name = socket.gethostname()
    try:
        host_ip = socket.gethostbyname(host_name)
    except socket.gaierror:
        host_ip = "127.0.0.1"

    return {
        "hostname": host_name,
        "host_ip": host_ip,
        "username": getpass.getuser(),
        "system_name": platform.system(),
        "local_id": get_local_site_id()
    }


def get_all_current_info() -> dict[str, Any]:
    """All information about current process in one dictionary."""

    return {
        "workstation": get_workstation_info(),
        "env": os.environ.copy(),
        "ayon": get_ayon_info(),
    }


def extract_ayon_info_to_file(
    dirpath: str, filename: str | None = None
) -> str:
    """Extract all current info to a file.

    It is possible to define only directory path. Filename is concatenated
    with AYON version, workstation site id and timestamp.

    Args:
        dirpath (str): Path to directory where file will be stored.
        filename (str | None): Filename. If not defined, it is generated.

    Returns:
        filepath (str): Full path to file where data were extracted.
    """
    if not filename:
        filename = "{}_{}.json".format(
            get_local_site_id(),
            datetime.datetime.now().strftime("%y%m%d%H%M%S")
        )
    filepath = os.path.join(dirpath, filename)
    data = get_all_current_info()
    if not os.path.exists(dirpath):
        os.makedirs(dirpath)

    with open(filepath, "w") as file_stream:
        json.dump(data, file_stream, indent=4)
    return filepath
