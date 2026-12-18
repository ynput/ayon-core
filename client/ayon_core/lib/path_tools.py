from __future__ import annotations

import os
import re
import platform
import subprocess
from typing import Iterable

import clique

from .log import Logger

log = Logger.get_logger(__name__)


def format_file_size(file_size: float, suffix: str | None = None) -> str:
    """Returns formatted string with size in appropriate unit.

    Args:
        file_size (float): Size of file in bytes.
        suffix (str | None): Suffix for formatted size. Default is 'B'
            (as bytes).

    Returns:
        str: Formatted size using proper unit and passed suffix (e.g. 7 MiB).
    """

    if suffix is None:
        suffix = "B"

    for unit in ["", "Ki", "Mi", "Gi", "Ti", "Pi", "Ei", "Zi"]:
        if abs(file_size) < 1024.0:
            return "%3.1f%s%s" % (file_size, unit, suffix)
        file_size /= 1024.0
    return "%.1f%s%s" % (file_size, "Yi", suffix)


def open_in_file_browser(path: str) -> None:
    """Open path in file browser of the OS.

    A directory is opened in the file browser. A file is selected in the
        file browser if the platform does support it, otherwise the
        directory of the file is opened.

    Args:
        path (str): Path to a directory or to a file.

    Raises:
        RuntimeError: If the platform is not supported.

    """
    path = os.path.normpath(path)
    is_file = os.path.isfile(path)
    platform_name = platform.system().lower()
    if platform_name == "windows":
        if is_file:
            subprocess.Popen(["explorer", "/select,", path])
        else:
            os.startfile(path)

    elif platform_name == "darwin":
        args = ["open", path]
        if is_file:
            # Reveal the file in Finder
            args.insert(1, "-R")
        subprocess.Popen(args)

    elif platform_name == "linux":
        if is_file:
            path = os.path.dirname(path)
        subprocess.Popen(["xdg-open", path])

    else:
        raise RuntimeError(f"Unknown platform {platform.system()}")


def create_hard_link(src_path: str, dst_path: str) -> None:
    """Create hardlink of file.

    Args:
        src_path(str): Full path to a file which is used as source for
            hardlink.
        dst_path(str): Full path to a file where a link of source will be
            added.
    """
    os.link(src_path, dst_path)


def collect_frames(files: Iterable[str]) -> dict[str, str | None]:
    """Returns dict of source path and its frame, if from sequence

    Uses clique as most precise solution, used when anatomy template that
    created files is not known.

    Assumption is that frames are separated by '.', negative frames are not
    allowed.

    Args:
        files (Iterable[str]): list of source paths (or set with single
            value)

    Returns:
        dict[str, str | None]: {'/folder/product_v001.0001.png': '0001', ....}
    """

    # clique.PATTERNS["frames"] supports only `.1001.exr` not `_1001.exr` so
    # we use a customized pattern.
    pattern = "[_.](?P<index>(?P<padding>0*)\\d+)\\.\\D+\\d?$"
    patterns = [pattern]
    collections, remainder = clique.assemble(
        files, minimum_items=1, patterns=patterns)

    sources_and_frames: dict[str, str | None] = {}
    if collections:
        for collection in collections:
            src_head = collection.head
            src_tail = collection.tail

            for index in collection.indexes:
                src_frame = collection.format("{padding}") % index
                src_file_name = "{}{}{}".format(
                    src_head, src_frame, src_tail)
                sources_and_frames[src_file_name] = src_frame
    else:
        sources_and_frames[remainder.pop()] = None

    return sources_and_frames


def _rreplace(s: str, a: str, b: str, n: int = 1) -> str:
    """Replace a with b in string s from right side n times."""
    return b.join(s.rsplit(a, n))


def version_up(filepath: str) -> str:
    """Version up filepath to a new non-existing version.

    Parses for a version identifier like `_v001` or `.v001`
    When no version present _v001 is appended as suffix.

    Args:
        filepath (str): full url

    Returns:
        str: filepath with increased version number

    """
    dirname = os.path.dirname(filepath)
    basename, ext = os.path.splitext(os.path.basename(filepath))

    regex = r"[._]v\d+"
    matches = re.findall(regex, str(basename), re.IGNORECASE)
    if not matches:
        log.info("Creating version...")
        new_label = "_v{version:03d}".format(version=1)
        new_basename = "{}{}".format(basename, new_label)
    else:
        label = matches[-1]
        version = re.search(r"\d+", label).group()
        padding = len(version)

        new_version = int(version) + 1
        new_version = '{version:0{padding}d}'.format(version=new_version,
                                                     padding=padding)
        new_label = label.replace(version, new_version, 1)
        new_basename = _rreplace(basename, label, new_label)
    new_filename = "{}{}".format(new_basename, ext)
    new_filename = os.path.join(dirname, new_filename)
    new_filename = os.path.normpath(new_filename)

    if new_filename == filepath:
        raise RuntimeError("Created path is the same as current file,"
                           "this is a bug")

    # We check for version clashes against the current file for any file
    # that matches completely in name up to the {version} label found. Thus
    # if source file was test_v001_test.txt we want to also check clashes
    # against test_v002.txt but do want to preserve the part after the version
    # label for our new filename
    clash_basename = new_basename
    if not clash_basename.endswith(new_label):
        index = (clash_basename.find(new_label))
        index += len(new_label)
        clash_basename = clash_basename[:index]

    for file in os.listdir(dirname):
        if file.endswith(ext) and file.startswith(clash_basename):
            log.info("Skipping existing version %s" % new_label)
            return version_up(new_filename)

    log.info("New version %s" % new_label)
    return new_filename


def get_version_from_path(file: str) -> str | None:
    """Find version number in file path string.

    Args:
        file (str): file path

    Returns:
        str | None: version number in string ('001')
    """

    pattern = re.compile(r"[\._]v([0-9]+)", re.IGNORECASE)
    try:
        return pattern.findall(file)[-1]
    except IndexError:
        log.error(
            "templates:get_version_from_workfile:"
            "`{}` missing version string."
            "Example `v004`".format(file)
        )
        return None


def get_last_version_from_path(
    path_dir: str, filter: list[str]
) -> str | None:
    """Find last version of given directory content.

    Args:
        path_dir (str): directory path
        filter (list[str]): list of strings used as file name filter

    Returns:
        str | None: file name with last version

    Example:
        last_version_file = get_last_version_from_path(
            "/project/shots/shot01/work", ["shot01", "compositing", "nk"])
    """

    assert os.path.isdir(path_dir), "`path_dir` argument needs to be directory"
    assert isinstance(filter, list) and (
        len(filter) != 0), "`filter` argument needs to be list and not empty"

    filtered_files = list()

    # form regex for filtering
    pattern = r".*".join(filter)

    for file in os.listdir(path_dir):
        if not re.findall(pattern, file):
            continue
        filtered_files.append(file)

    if filtered_files:
        filtered_files.sort()
        return filtered_files[-1]

    return None
