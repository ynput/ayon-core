from __future__ import annotations

import os
import sys
import json
import datetime
import platform
import getpass
import socket
import importlib.metadata
from typing import TYPE_CHECKING, Any

import ayon_api

from .execute import get_ayon_launcher_args
from .local_settings import get_local_site_id

if TYPE_CHECKING:
    from ayon_core.addon import AddonsManager


def get_ayon_launcher_version():
    """Get AYON launcher version.

    Returns:
        str: Version string.

    """
    version_filepath = os.path.join(os.environ["AYON_ROOT"], "version.py")
    if not os.path.exists(version_filepath):
        return None
    content = {}
    with open(version_filepath, "r") as stream:
        exec(stream.read(), content)
    return content["__version__"]


def is_in_ayon_launcher_process():
    """Determine if current process is running from AYON launcher.

    Returns:
        bool: True if running from AYON launcher.

    """
    ayon_executable_path = os.path.normpath(os.environ["AYON_EXECUTABLE"])
    executable_path = os.path.normpath(sys.executable)
    return ayon_executable_path == executable_path


def is_running_from_build():
    """Determine if current process is running from build or code.

    Returns:
        bool: True if running from build.

    """
    executable_path = os.environ["AYON_EXECUTABLE"]
    executable_filename = os.path.basename(executable_path)
    if "python" in executable_filename.lower():
        return False
    return True


def is_using_ayon_console():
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


def _get_bundle_mode() -> str:
    """Mode of the bundle used by the process.

    Returns:
        str: 'dev', 'staging' or 'production'.

    """
    if is_dev_mode_enabled():
        return "dev"
    if is_staging_enabled():
        return "staging"
    return "production"


def get_ayon_info():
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
        "server_url": os.environ["AYON_SERVER_URL"],
        "server_version": ayon_api.get_server_version(),
        "bundle_name": os.environ["AYON_BUNDLE_NAME"],
        "bundle_mode": _get_bundle_mode(),
        "python_version": platform.python_version(),
        "python_architecture": platform.machine(),
    }


def get_ayon_user_info() -> dict[str, str | None]:
    """AYON user of the process with the user level shown on server.

    Returns:
        dict[str, str | None]: User 'name', 'full_name' and 'level' which
            is 'admin', 'service', 'manager' or 'user'.

    """
    user = ayon_api.get_user()
    user_data = user["data"]
    level = "user"
    if user_data.get("isAdmin"):
        level = "admin"
    elif user_data.get("isService"):
        level = "service"
    elif user_data.get("isManager"):
        level = "manager"
    return {
        "name": user["name"],
        "full_name": user["attrib"].get("fullName"),
        "level": level,
    }


def _get_system_version() -> str:
    """Operating system name with its version.

    For example 'Windows 11 (10.0.26100)', 'Rocky Linux 9.4 (Blue Onyx)'
        or 'macOS 15.1'.

    """
    system_name = platform.system()
    if system_name == "Windows":
        release, version, _, _ = platform.win32_ver()
        # Python < 3.12 reports Windows 11 as release '10'
        if release == "10" and sys.getwindowsversion().build >= 22000:
            release = "11"
        return f"Windows {release} ({version})"

    if system_name == "Darwin":
        return f"macOS {platform.mac_ver()[0]}"

    if system_name == "Linux":
        # 'freedesktop_os_release' is available since Python 3.10
        try:
            return platform.freedesktop_os_release()["PRETTY_NAME"]
        except (AttributeError, OSError, KeyError):
            pass

    return f"{system_name} {platform.release()}"


def get_workstation_info():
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
        "system_version": _get_system_version(),
        "site_id": get_local_site_id()
    }


def get_dependency_package_info() -> dict[str, Any] | None:
    """Dependency package used by the process and its python packages.

    Returns:
        dict[str, Any] | None: Package 'name', its 'path' in 'sys.path' and
            python 'packages' with their versions. None if no dependency
            package is used.

    """
    dependencies_dir = os.getenv("AYON_DEPENDENCIES_DIR")
    if not dependencies_dir:
        return None

    dependencies_dir = os.path.normcase(os.path.normpath(dependencies_dir))
    for path in sys.path:
        package_dir = os.path.dirname(os.path.normpath(path))
        if os.path.normcase(os.path.dirname(package_dir)) != dependencies_dir:
            continue

        packages = {
            dist.metadata["Name"]: dist.version
            for dist in importlib.metadata.distributions(path=[path])
        }
        return {
            "name": os.path.basename(package_dir),
            "path": path,
            "packages": dict(
                sorted(packages.items(), key=lambda item: item[0].lower())
            ),
        }
    return None


def get_all_current_info(
    addons_manager: AddonsManager | None = None,
) -> dict[str, Any]:
    """All information about current process in one dictionary.

    Args:
        addons_manager (AddonsManager | None): Manager used to report
            versions of loaded addons.

    """
    output = {
        "workstation": get_workstation_info(),
        "env": os.environ.copy(),
        "ayon": get_ayon_info(),
        "ayon_user": get_ayon_user_info(),
        "dependency_package": get_dependency_package_info(),
    }
    if addons_manager is not None:
        output["addons"] = addons_manager.get_addons_info()
    return output


def extract_ayon_info_to_file(
    dirpath: str,
    filename: str | None = None,
    addons_manager: AddonsManager | None = None,
) -> str:
    """Extract all current info to a file.

    It is possible to define only directory path. Filename is concatenated
    with AYON version, workstation site id and timestamp.

    Args:
        dirpath (str): Path to directory where file will be stored.
        filename (Optional[str]): Filename. If not defined, it is generated.
        addons_manager (AddonsManager | None): Manager used to report
            versions of loaded addons.

    Returns:
        filepath (str): Full path to file where data were extracted.
    """
    if not filename:
        filename = "{}_{}.json".format(
            get_local_site_id(),
            datetime.datetime.now().strftime("%y%m%d%H%M%S")
        )
    filepath = os.path.join(dirpath, filename)
    data = get_all_current_info(addons_manager)
    if not os.path.exists(dirpath):
        os.makedirs(dirpath)

    with open(filepath, "w") as file_stream:
        json.dump(data, file_stream, indent=4)
    return filepath
