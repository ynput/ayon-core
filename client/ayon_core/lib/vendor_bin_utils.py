from __future__ import annotations

import functools
import os
import platform
import subprocess
import tempfile
from typing import Any, Callable, Iterable

from .log import Logger

log = Logger.get_logger("Vendor utils")


class ToolNotFoundError(Exception):
    """Raised when tool arguments are not found."""


class CachedToolPaths:
    """Cache already used and discovered tools and their executables.

    Discovering path can take some time and can trigger subprocesses so it's
    better to cache the paths on first get.
    """

    _cached_paths: dict[str, str | None] = {}

    @classmethod
    def is_tool_cached(cls, tool: str) -> bool:
        return tool in cls._cached_paths

    @classmethod
    def get_executable_path(cls, tool: str) -> str | None:
        return cls._cached_paths.get(tool)

    @classmethod
    def cache_executable_path(cls, tool: str, path: str | None) -> None:
        cls._cached_paths[tool] = path


def is_file_executable(filepath: str | None) -> bool:
    """Filepath lead to executable file.

    Args:
        filepath(str | None): Full path to file.
    """
    if not filepath:
        return False

    if os.path.isfile(filepath):
        if os.access(filepath, os.X_OK):
            return True

        log.info(
            "Filepath is not available for execution \"{}\"".format(filepath)
        )
    return False


def find_executable(executable: str) -> str | None:
    """Find full path to executable.

    Also tries additional extensions if passed executable does not contain one.

    Paths where it is looked for executable is defined by 'PATH' environment
    variable, 'os.confstr("CS_PATH")' or 'os.defpath'.

    Args:
        executable(str): Name of executable with or without extension. Can be
            path to file.

    Returns:
        str | None: Full path to executable with extension which was
            found otherwise None.
    """

    # Skip if passed path is file
    if is_file_executable(executable):
        return executable

    low_platform = platform.system().lower()
    _, ext = os.path.splitext(executable)

    # Prepare extensions to check
    exts = set()
    if ext:
        exts.add(ext.lower())

    else:
        # Add other possible extension variants only if passed executable
        #   does not have any
        if low_platform == "windows":
            exts |= {".exe", ".ps1", ".bat"}
            for ext in os.getenv("PATHEXT", "").split(os.pathsep):
                exts.add(ext.lower())

        else:
            exts |= {".sh"}

    # Executable is a path but there may be missing extension
    #   - this can happen primarily on windows where
    #       e.g. "ffmpeg" should be "ffmpeg.exe"
    exe_dir, exe_filename = os.path.split(executable)
    if exe_dir and os.path.isdir(exe_dir):
        for filename in os.listdir(exe_dir):
            filepath = os.path.join(exe_dir, filename)
            basename, ext = os.path.splitext(filename)
            if (
                basename == exe_filename
                and ext.lower() in exts
                and is_file_executable(filepath)
            ):
                return filepath

    # A path with directory never matches a file name in PATH
    if exe_dir:
        return None

    # Get paths where to look for executable
    path_str = os.environ.get("PATH", None)
    if path_str is None:
        if hasattr(os, "confstr"):
            path_str = os.confstr("CS_PATH")
        elif hasattr(os, "defpath"):
            path_str = os.defpath

    if not path_str:
        return None

    paths = path_str.split(os.pathsep)
    for path in paths:
        if not os.path.isdir(path):
            continue
        for filename in os.listdir(path):
            filepath = os.path.abspath(os.path.join(path, filename))
            # Filename matches executable exactly
            if filename == executable and is_file_executable(filepath):
                return filepath

            basename, ext = os.path.splitext(filename)
            if (
                basename == executable
                and ext.lower() in exts
                and is_file_executable(filepath)
            ):
                return filepath

    return None


def find_tool_in_custom_paths(
    paths: Iterable[str],
    tool: str,
    validation_func: Callable[[str], bool] | None = None,
) -> str | None:
    """Find a tool executable in custom paths.

    Args:
        paths (Iterable[str]): Iterable of paths where to look for tool.
        tool (str): Name of tool (binary file) to find in passed paths.
        validation_func (Callable[[str], bool] | None): Custom
            validation function of path.
            Function must expect one argument which is path to executable.
            If not passed only 'find_executable' is used to be able identify
            if path is valid.

    Reuturns:
        str | None: Path to validated executable or None if was not
            found.
    """

    for path in paths:
        # Skip empty strings
        if not path:
            continue

        # Handle cases when path is just an executable
        #   - it allows to use executable from PATH
        #   - basename must match 'tool' value (without extension)
        extless_path, _ext = os.path.splitext(path)
        if extless_path == tool:
            executable_path = find_executable(tool)
            if executable_path and (
                validation_func is None
                or validation_func(executable_path)
            ):
                return executable_path
            continue

        # Normalize path because it should be a path and check if exists
        normalized = os.path.normpath(path)
        if not os.path.exists(normalized):
            continue

        # Note: Path can be both file and directory

        # If path is a file validate it
        if os.path.isfile(normalized):
            basename, _ext = os.path.splitext(os.path.basename(path))
            # Check if the filename has actually the sane bane as 'tool'
            if basename == tool:
                executable_path = find_executable(normalized)
                if executable_path and (
                    validation_func is None
                    or validation_func(executable_path)
                ):
                    return executable_path

        # Check if path is a directory and look for tool inside the dir
        if os.path.isdir(normalized):
            executable_path = find_executable(os.path.join(normalized, tool))
            if executable_path and (
                validation_func is None
                or validation_func(executable_path)
            ):
                return executable_path
    return None


def _check_args_returncode(args: list[str]) -> bool:
    try:
        kwargs: dict[str, Any] = {}
        if platform.system().lower() == "windows":
            kwargs["creationflags"] = (
                subprocess.CREATE_NEW_PROCESS_GROUP
                | getattr(subprocess, "DETACHED_PROCESS", 0)
                | getattr(subprocess, "CREATE_NO_WINDOW", 0)
            )

        with tempfile.TemporaryFile() as stderr_file:
            proc = subprocess.Popen(
                args,
                stdout=subprocess.DEVNULL,
                stderr=stderr_file,
                **kwargs
            )
            proc.wait()
            stderr_file.seek(0)
            stderr = stderr_file.read()

    except Exception as exc:
        log.warning(f"Failed to run {args}: {exc}")
        return False

    if proc.returncode == 0:
        return True

    output = stderr.decode(errors="replace")
    output_tail = "\n".join(output.strip().splitlines()[-5:])
    log.warning(
        f"{args} failed with return code {proc.returncode}:\n{output_tail}"
    )
    return False


def _oiio_executable_validation(args: str | list[str]) -> bool:
    """Validate oiio tool executable if can be executed.

    Validation has 2 steps. First is using 'find_executable' to fill possible
    missing extension or fill directory then launch executable and validate
    that it can be executed. For that is used '--help' argument which is fast
    and does not need any other inputs.

    Any possible crash of missing libraries or invalid build should be caught.

    Main reason is to validate if executable can be executed on OS just running
    which can be issue ob linux machines.

    Note:
        It does not validate if the executable is really a oiio tool which
            should be used.

    Args:
        args (str | list[str]): Arguments to launch tool or
            path to tool executable.

    Returns:
        bool: Filepath is valid executable.
    """

    if not args:
        return False

    if not isinstance(args, list):
        filepath = find_executable(args)
        if not filepath:
            return False
        args = [filepath]
    return _check_args_returncode(args + ["--help"])


def _get_ayon_oiio_tool_args(tool_name: str) -> list[str] | None:
    try:
        # Use 'ayon-third-party' addon to get oiio arguments
        from ayon_third_party import get_oiio_arguments
    except Exception:
        print("!!! Failed to import 'ayon_third_party' addon.")
        return None

    try:
        return get_oiio_arguments(tool_name)
    except Exception as exc:
        print("!!! Failed to get OpenImageIO args. Reason: {}".format(exc))
    return None


def get_oiio_tools_path(tool: str = "oiiotool") -> str | None:
    """Path to OpenImageIO tool executables.

    On Windows it adds .exe extension if missing from tool argument.

    Args:
        tool (str): Tool name 'oiiotool', 'maketx', etc.
            Default is "oiiotool".

    Returns:
        str | None: Full path to tool executable or None if not found.
    """

    if CachedToolPaths.is_tool_cached(tool):
        return CachedToolPaths.get_executable_path(tool)

    args = _get_ayon_oiio_tool_args(tool)
    if args:
        if len(args) > 1:
            raise ValueError(
                "AYON oiio arguments consist of multiple arguments."
            )
        tool_executable_path: str | None = args[0]
        CachedToolPaths.cache_executable_path(tool, tool_executable_path)
        return tool_executable_path

    custom_paths_str = os.environ.get("AYON_OIIO_PATHS") or ""
    tool_executable_path = find_tool_in_custom_paths(
        custom_paths_str.split(os.pathsep),
        tool,
        _oiio_executable_validation
    )

    # Look to PATH for the tool
    if not tool_executable_path:
        from_path = find_executable(tool)
        if from_path and _oiio_executable_validation(from_path):
            tool_executable_path = from_path

    CachedToolPaths.cache_executable_path(tool, tool_executable_path)
    return tool_executable_path


def get_oiio_tool_args(tool_name: str, *extra_args: str) -> list[str]:
    """Arguments to launch OpenImageIO tool.

    Args:
        tool_name (str): Tool name 'oiiotool', 'maketx', etc.
        *extra_args (str): Extra arguments to add to after tool arguments.

    Returns:
        list[str]: List of arguments.
    """

    extra_args = list(extra_args)

    args = _get_ayon_oiio_tool_args(tool_name)
    if args:
        return args + extra_args

    path = get_oiio_tools_path(tool_name)
    if path:
        return [path] + extra_args
    raise ToolNotFoundError(
        "OIIO '{}' tool not found or failed to run."
        " Check the log for details.".format(tool_name)
    )


def _ffmpeg_executable_validation(args: str | list[str]) -> bool:
    """Validate ffmpeg tool executable if can be executed.

    Validation has 2 steps. First is using 'find_executable' to fill possible
    missing extension or fill directory then launch executable and validate
    that it can be executed. For that is used '-version' argument which is fast
    and does not need any other inputs.

    Any possible crash of missing libraries or invalid build should be caught.

    Main reason is to validate if executable can be executed on OS just running
    which can be issue ob linux machines.

    Note:
        It does not validate if the executable is really a ffmpeg tool.

    Args:
        args (str | list[str]): Arguments to launch tool or
            path to tool executable.

    Returns:
        bool: Filepath is valid executable.
    """

    if not args:
        return False

    if not isinstance(args, list):
        filepath = find_executable(args)
        if not filepath:
            return False
        args = [filepath]
    return _check_args_returncode(args + ["--help"])


def _get_ayon_ffmpeg_tool_args(tool_name: str) -> list[str] | None:
    try:
        # Use 'ayon-third-party' addon to get ffmpeg arguments
        from ayon_third_party import get_ffmpeg_arguments

    except Exception:
        print("!!! Failed to import 'ayon_third_party' addon.")
        return None

    try:
        return get_ffmpeg_arguments(tool_name)
    except Exception as exc:
        print("!!! Failed to get FFmpeg args. Reason: {}".format(exc))
    return None


def get_ffmpeg_tool_path(tool: str = "ffmpeg") -> str | None:
    """Path to vendorized FFmpeg executable.

    Args:
        tool (str): Tool name 'ffmpeg', 'ffprobe', etc.
            Default is "ffmpeg".

    Returns:
        str | None: Full path to ffmpeg executable or None if not found.
    """

    if CachedToolPaths.is_tool_cached(tool):
        return CachedToolPaths.get_executable_path(tool)

    args = _get_ayon_ffmpeg_tool_args(tool)
    if args is not None:
        if len(args) > 1:
            raise ValueError(
                "AYON ffmpeg arguments consist of multiple arguments."
            )
        tool_executable_path: str | None = args[0]
        CachedToolPaths.cache_executable_path(tool, tool_executable_path)
        return tool_executable_path

    custom_paths_str = os.environ.get("AYON_FFMPEG_PATHS") or ""
    tool_executable_path = find_tool_in_custom_paths(
        custom_paths_str.split(os.pathsep),
        tool,
        _ffmpeg_executable_validation
    )

    # Look to PATH for the tool
    if not tool_executable_path:
        from_path = find_executable(tool)
        if from_path and _ffmpeg_executable_validation(from_path):
            tool_executable_path = from_path

    CachedToolPaths.cache_executable_path(tool, tool_executable_path)
    return tool_executable_path


def get_ffmpeg_tool_args(tool_name: str, *extra_args: str) -> list[str]:
    """Arguments to launch FFmpeg tool.

    Args:
        tool_name (str): Tool name 'ffmpeg', 'ffprobe', exc.
        *extra_args (str): Extra arguments to add to after tool arguments.

    Returns:
        list[str]: List of arguments.
    """

    extra_args = list(extra_args)

    args = _get_ayon_ffmpeg_tool_args(tool_name)
    if args:
        return args + extra_args

    executable_path = get_ffmpeg_tool_path(tool_name)
    if executable_path:
        return [executable_path] + extra_args
    raise ToolNotFoundError(
        "FFmpeg '{}' tool not found or failed to run."
        " Check the log for details.".format(tool_name)
    )


@functools.lru_cache
def get_ffmpeg_supported_options(mode: str = "long") -> set[str]:
    """Get all the options supported by the current FFmpeg version.

    Args:
        mode: Which version of the help message to parse
            Can be "long", "full" or "" (for short)
            Default is "long"

    Returns:
        set[str]: All the options supported by the current FFmpeg version.

    """
    result = subprocess.run(
        get_ffmpeg_tool_args("ffmpeg", "-h", mode),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )

    options: set[str] = set()
    for line in result.stdout.splitlines():
        option = line.lstrip()
        if not option.startswith("-"):
            continue
        option = option.split(" ", maxsplit=1)[0]  # remove description
        option = option.split("[", maxsplit=1)[0]  # remove stream_specifier
        option = option.lstrip("-")
        if not option:
            continue

        options.add(option)

    return options


def is_ffmpeg_option_supported(option: str) -> bool:
    """True if the current version of ffmpeg supports the given option."""
    return option in get_ffmpeg_supported_options()


@functools.lru_cache
def get_ffmpeg_available_encoders() -> set[str]:
    """Names of video/audio encoders the current FFmpeg build provides.

    Parses ``ffmpeg -encoders``. The encoder (e.g. 'libsvtav1',
    'libaom-av1', 'av1_nvenc') is the concrete implementation of a codec
    and is build dependent, unlike the codec name ('av1') reported by
    ffprobe. Use this to pick an encoder that actually exists instead of
    hardcoding one that may be missing from a studio's FFmpeg build.

    Returns:
        set[str]: Available encoder names.

    """
    result = subprocess.run(
        get_ffmpeg_tool_args("ffmpeg", "-hide_banner", "-encoders"),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )

    encoders: set[str] = set()
    # Each encoder line looks like:
    #   " V....D libsvtav1    SVT-AV1(Scalable Video ...) (codec av1)"
    # The capability flags block comes first, then the encoder name.
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        flags = parts[0]
        # Flags are exactly 6 chars, first is the media type (V/A/S).
        if len(flags) != 6 or flags[0] not in "VAS":
            continue
        encoders.add(parts[1])

    return encoders


def is_ffmpeg_encoder_available(encoder: str) -> bool:
    """True if the current FFmpeg build provides the given encoder."""
    return encoder in get_ffmpeg_available_encoders()


@functools.lru_cache(maxsize=None)
def is_oiio_supported() -> bool:
    """Checks if oiiotool is configured for this platform.

    The result is cached per process because the validation launches
    oiiotool in a subprocess, which can be slow, e.g. when the executable
    lives on a network share. Use 'is_oiio_supported.cache_clear()' to force
    a new check.

    Returns:
        bool: OIIO tool executable is available.
    """

    try:
        args = get_oiio_tool_args("oiiotool")
    except ToolNotFoundError:
        args = None
    if not args:
        log.debug("OIIOTool is not configured or not present.")
        return False
    return _oiio_executable_validation(args)
