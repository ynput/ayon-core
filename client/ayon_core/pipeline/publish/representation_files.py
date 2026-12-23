"""SKETCH: structured description of representation files during publish.

Problem: ``repre["files"]`` is ``str`` or ``list[str]`` and every plugin
re-guesses what it is (sequence? udim? which number is the frame? are the
first frames handles or slate?). This module keeps ``repre["files"]``
untouched for backwards compatibility and adds a side-car description
stored under ``repre["filesInfo"]`` (JSON serializable, survives farm
metadata). Plugins read it via ``get_representation_files(repre)`` which
falls back to inference from the legacy value when the side-car is missing
or stale.
"""
from __future__ import annotations

import re
import copy
from dataclasses import dataclass, replace
from enum import Enum
from typing import Any, Iterable, Optional, Union

REPRE_FILES_INFO_KEY = "filesInfo"
_DATA_VERSION = 1

# UDIM tiles are 1001-1999 (10 tiles wide, up to 100 rows)
_UDIM_RANGE = range(1001, 2000)
_DIGITS_RE = re.compile(r"(?<![0-9])([0-9]+)")


class RepresentationFilesError(ValueError):
    """Files can't be described without guessing.

    Raised instead of guessing so the producer declares the files
    explicitly, or the plugin that changed them updates the description.
    """


class FilesKind(str, Enum):
    single = "single"
    sequence = "sequence"
    udim = "udim"
    # Animated UDIMs, e.g. 'tex.<frame>.<udim>.exr'
    udim_sequence = "udim_sequence"
    # Multiple files that are not a sequence (e.g. texture set, USD layers)
    bundle = "bundle"


class FileRole(str, Enum):
    main = "main"
    handle_start = "handle_start"
    handle_end = "handle_end"
    slate = "slate"


@dataclass
class RepresentationFile:
    """One file of representation.

    Attributes:
        name: Filename relative to staging dir (as in legacy 'files').
        file_frame: Frame number written in the filename.
        frame: Frame on product timeline this file represents. Differs
            from 'file_frame' when rendered with an offset (e.g. rendered
            1-100 for shot 1001-1100).
        udim: UDIM tile in the filename.
        role: Main frame, handle, or slate.
    """
    name: str
    file_frame: Optional[int] = None
    frame: Optional[int] = None
    udim: Optional[int] = None
    role: FileRole = FileRole.main

    @property
    def is_handle(self) -> bool:
        return self.role in (FileRole.handle_start, FileRole.handle_end)

    @property
    def is_slate(self) -> bool:
        return self.role is FileRole.slate


@dataclass
class RepresentationFiles:
    """Files of a representation with knowledge about what they are.

    Attributes:
        kind: What kind of file set it is.
        files: Files sorted by (frame, udim).
        template: Filename template using '{frame}' and/or '{udim}'
            keys with python format padding, e.g.
            'beauty.{frame:0>4}.exr'. 'None' for single and bundle.
        frame_padding: Padding of frame number in filename.
        explicit: Description was set by producer, not inferred.
    """
    kind: FilesKind
    files: list[RepresentationFile]
    template: Optional[str] = None
    frame_padding: Optional[int] = None
    explicit: bool = False

    # ---- construction ----------------------------------------------------
    @classmethod
    def single(cls, name: str, udim: Optional[int] = None):
        kind = FilesKind.udim if udim is not None else FilesKind.single
        return cls(
            kind, [RepresentationFile(name, udim=udim)], explicit=True
        )

    @classmethod
    def bundle(cls, names: Iterable[str]):
        return cls(
            FilesKind.bundle,
            [RepresentationFile(name) for name in names],
            explicit=True,
        )

    @classmethod
    def sequence(
        cls,
        template: str,
        file_frames: Iterable[int],
        *,
        frame_start: Optional[int] = None,
        handle_start: int = 0,
        handle_end: int = 0,
        slate_frames: int = 0,
    ):
        """Producer knows exactly what was written.

        Args:
            template: e.g. 'beauty.{frame:0>4}.exr'.
            file_frames: Frame numbers that are in filenames.
            frame_start: Product frame of first *main* frame (without
                handles/slate). Defaults to file frame of first main frame.
        """
        file_frames = sorted(file_frames)
        files = [
            RepresentationFile(template.format(frame=f), file_frame=f)
            for f in file_frames
        ]
        obj = cls(
            FilesKind.sequence,
            files,
            template=template,
            frame_padding=_padding_from_template(template, "frame"),
            explicit=True,
        )
        obj._assign_roles_and_frames(
            frame_start, handle_start, handle_end, slate_frames
        )
        return obj

    @classmethod
    def from_filenames(
        cls,
        names: Union[str, list[str], tuple[str, ...]],
        *,
        is_udim: bool = False,
        frame_start: Optional[int] = None,
        handle_start: int = 0,
        handle_end: int = 0,
        slate_frames: int = 0,
    ) -> "RepresentationFiles":
        """Infer description from legacy 'files' value.

        This is the single place where guessing happens, instead of each
        plugin calling 'clique.assemble' with its own assumptions. Only
        unambiguous cases are inferred, anything else raises.

        Raises:
            RepresentationFilesError: Files are not a single file, one
                frame sequence, one UDIM set or one animated UDIM set,
                or the slate and handle counts don't fit the frames.
        """
        if isinstance(names, str):
            if is_udim:
                udim = _last_udim_in_name(names)
                if udim is None:
                    raise RepresentationFilesError(
                        f"Representation is marked as UDIM but '{names}'"
                        " has no UDIM number."
                    )
                return cls(
                    FilesKind.udim,
                    [RepresentationFile(names, udim=udim)],
                )
            return cls(FilesKind.single, [RepresentationFile(names)])

        names = list(names)
        if not names:
            raise RepresentationFilesError("Representation has no files.")
        if len(set(names)) != len(names):
            raise RepresentationFilesError(
                f"Representation has duplicated files: {names}"
            )
        if len(names) == 1:
            return cls.from_filenames(names[0], is_udim=is_udim)

        parsed = [_split_digits(name) for name in names]
        shapes = {tuple(p[0]) for p in parsed}
        if len(shapes) != 1:
            raise RepresentationFilesError(
                "Files differ in more than numbers, they are not a"
                " sequence. Declare them with 'RepresentationFiles.bundle'."
                f" Files: {names}"
            )

        number_count = len(parsed[0][1])
        varying = [
            idx for idx in range(number_count)
            if len({p[1][idx] for p in parsed}) > 1
        ]
        if len(varying) > 2:
            raise RepresentationFilesError(
                f"{len(varying)} numbers change between files, expected"
                " a frame, a UDIM, or both. Declare the files"
                f" explicitly. Files: {names}"
            )

        frame_idx = udim_idx = None
        if len(varying) == 1:
            if is_udim:
                udim_idx = varying[0]
            else:
                frame_idx = varying[0]
        else:
            # Two varying numbers: one is the frame and one the UDIM.
            #   Only infer it when the representation is marked as UDIM
            #   and exactly one of the numbers is in UDIM range.
            in_range = [
                idx for idx in varying
                if all(int(p[1][idx]) in _UDIM_RANGE for p in parsed)
            ]
            if not is_udim or len(in_range) != 1:
                raise RepresentationFilesError(
                    "Two numbers change between files and it is not"
                    " clear which one is the frame and which the UDIM."
                    " Mark the representation as UDIM or declare the"
                    f" files explicitly. Files: {names}"
                )
            udim_idx = in_range[0]
            frame_idx = next(idx for idx in varying if idx != udim_idx)

        static_parts = parsed[0][0]
        first_numbers = parsed[0][1]
        frame_padding = None
        if frame_idx is not None:
            frame_padding = _detect_padding(
                [p[1][frame_idx] for p in parsed]
            )
        template = _build_template(
            static_parts, first_numbers, frame_idx, udim_idx, frame_padding
        )

        files = []
        for name, (_, numbers) in zip(names, parsed):
            files.append(RepresentationFile(
                name,
                file_frame=(
                    int(numbers[frame_idx]) if frame_idx is not None else None
                ),
                udim=int(numbers[udim_idx]) if udim_idx is not None else None,
            ))
        files.sort(key=lambda f: (f.file_frame or 0, f.udim or 0))

        if frame_idx is not None and udim_idx is not None:
            kind = FilesKind.udim_sequence
        elif frame_idx is not None:
            kind = FilesKind.sequence
        else:
            kind = FilesKind.udim

        obj = cls(kind, files, template, frame_padding)
        if frame_idx is not None:
            obj._assign_roles_and_frames(
                frame_start, handle_start, handle_end, slate_frames
            )
        return obj

    # ---- queries ---------------------------------------------------------
    @property
    def is_sequence(self) -> bool:
        return self.kind in (FilesKind.sequence, FilesKind.udim_sequence)

    @property
    def is_udim(self) -> bool:
        return self.kind in (FilesKind.udim, FilesKind.udim_sequence)

    @property
    def names(self) -> list[str]:
        return [f.name for f in self.files]

    @property
    def file_frames(self) -> list[int]:
        return _unique(f.file_frame for f in self.files)

    @property
    def frames(self) -> list[int]:
        return _unique(f.frame for f in self.files)

    @property
    def udims(self) -> list[int]:
        return _unique(f.udim for f in self.files)

    @property
    def missing_file_frames(self) -> list[int]:
        frames = self.file_frames
        if not frames:
            return []
        present = set(frames)
        return [
            f for f in range(frames[0], frames[-1] + 1) if f not in present
        ]

    def filtered(self, *roles: FileRole) -> "RepresentationFiles":
        """Copy with only files of given roles (e.g. without handles)."""
        return replace(
            self, files=[f for f in self.files if f.role in roles]
        )

    def main(self) -> "RepresentationFiles":
        return self.filtered(FileRole.main)

    def get_file(
        self,
        frame: Optional[int] = None,
        udim: Optional[int] = None,
        *,
        file_frame: Optional[int] = None,
    ) -> Optional[RepresentationFile]:
        for repre_file in self.files:
            if frame is not None and repre_file.frame != frame:
                continue
            if file_frame is not None and repre_file.file_frame != file_frame:
                continue
            if udim is not None and repre_file.udim != udim:
                continue
            return repre_file
        return None

    def format_name(
        self, frame: Optional[int] = None, udim: Optional[int] = None
    ) -> str:
        if not self.template:
            raise ValueError(f"'{self.kind.value}' files have no template.")
        return self.template.format(frame=frame, udim=udim)

    def to_tokenized(self, frame_token="####", udim_token="<UDIM>") -> str:
        """Template for DCCs/ffmpeg, e.g. 'beauty.%04d.exr'."""
        if not self.template:
            raise ValueError(f"'{self.kind.value}' files have no template.")
        if frame_token == "####" and self.frame_padding:
            frame_token = "#" * self.frame_padding
        return re.sub(
            r"\{(frame|udim)[^}]*\}",
            lambda m: frame_token if m.group(1) == "frame" else udim_token,
            self.template,
        )

    # ---- legacy & serialization -----------------------------------------
    def to_legacy(self) -> Union[str, list[str]]:
        if self.kind in (FilesKind.single, FilesKind.udim) and (
            len(self.files) == 1
        ):
            return self.files[0].name
        return self.names

    def to_data(self) -> dict[str, Any]:
        return {
            "version": _DATA_VERSION,
            "kind": self.kind.value,
            "template": self.template,
            "frame_padding": self.frame_padding,
            "explicit": self.explicit,
            "files": [
                {
                    "name": f.name,
                    "file_frame": f.file_frame,
                    "frame": f.frame,
                    "udim": f.udim,
                    "role": f.role.value,
                }
                for f in self.files
            ],
        }

    @classmethod
    def from_data(cls, data: dict[str, Any]) -> "RepresentationFiles":
        return cls(
            kind=FilesKind(data["kind"]),
            template=data.get("template"),
            frame_padding=data.get("frame_padding"),
            explicit=data.get("explicit", False),
            files=[
                RepresentationFile(
                    name=f["name"],
                    file_frame=f.get("file_frame"),
                    frame=f.get("frame"),
                    udim=f.get("udim"),
                    role=FileRole(f.get("role", "main")),
                )
                for f in data["files"]
            ],
        )

    # ---- internals -------------------------------------------------------
    def _assign_roles_and_frames(
        self,
        frame_start: Optional[int],
        handle_start: int,
        handle_end: int,
        slate_frames: int,
    ) -> None:
        file_frames = self.file_frames
        if not file_frames:
            return
        expected = slate_frames + handle_start + handle_end
        if len(file_frames) <= expected:
            raise RepresentationFilesError(
                f"{len(file_frames)} frames can't contain {slate_frames}"
                f" slate and {handle_start}/{handle_end} handle frames"
                " and at least one main frame."
            )

        role_by_file_frame = {}
        for idx, file_frame in enumerate(file_frames):
            if idx < slate_frames:
                role = FileRole.slate
            elif idx < slate_frames + handle_start:
                role = FileRole.handle_start
            elif idx >= len(file_frames) - handle_end:
                role = FileRole.handle_end
            else:
                role = FileRole.main
            role_by_file_frame[file_frame] = role

        first_main = file_frames[slate_frames + handle_start]
        offset = 0 if frame_start is None else frame_start - first_main
        for repre_file in self.files:
            repre_file.role = role_by_file_frame[repre_file.file_frame]
            repre_file.frame = repre_file.file_frame + offset


# ---- representation helpers ---------------------------------------------
def set_representation_files(
    repre: dict[str, Any], repre_files: RepresentationFiles
) -> None:
    """Set both legacy 'files' and the side-car description."""
    repre["files"] = repre_files.to_legacy()
    repre[REPRE_FILES_INFO_KEY] = repre_files.to_data()


def get_representation_files(
    repre: dict[str, Any],
    instance_data: Optional[dict[str, Any]] = None,
) -> RepresentationFiles:
    """Get description of representation files.

    Uses side-car data when present, otherwise infers the description
    from 'files'.

    Raises:
        RepresentationFilesError: Side-car doesn't match 'files' because
            a plugin changed 'files' without
            'set_representation_files', or the files can't be inferred.
    """
    legacy = repre["files"]
    legacy_names = [legacy] if isinstance(legacy, str) else list(legacy)
    data = repre.get(REPRE_FILES_INFO_KEY)
    if data:
        repre_files = RepresentationFiles.from_data(data)
        if sorted(repre_files.names) != sorted(legacy_names):
            # Re-inferring would silently assign wrong frames and roles
            #   (e.g. after a slate frame was removed from 'files').
            raise RepresentationFilesError(
                f"Representation '{repre.get('name')}' has"
                f" '{REPRE_FILES_INFO_KEY}' that doesn't match its 'files'."
                " A plugin changed 'files' without"
                " 'set_representation_files'."
            )
        return repre_files

    instance_data = instance_data or {}

    def _get(key, default=None):
        value = repre.get(key)
        if value is None:
            value = instance_data.get(key, default)
        return value

    has_handles = "no-handles" not in (repre.get("tags") or [])
    return RepresentationFiles.from_filenames(
        copy.copy(legacy),
        is_udim=bool(repre.get("udim")),
        frame_start=_get("frameStart"),
        handle_start=int(_get("handleStart", 0) or 0) if has_handles else 0,
        handle_end=int(_get("handleEnd", 0) or 0) if has_handles else 0,
        slate_frames=int(_get("slateFrames", 0) or 0),
    )


# ---- parsing helpers ----------------------------------------------------
def _split_digits(name: str) -> tuple[list[str], list[str]]:
    """'a_v001.1001.exr' -> (['a_v', '.', '.exr'], ['001', '1001'])."""
    parts = _DIGITS_RE.split(name)
    return parts[0::2], parts[1::2]


def _detect_padding(values: list[str]) -> int:
    # Zero padded number tells padding exactly ('0998' -> 4), otherwise
    # padding is the shortest length (998, 1002 -> 3 == no padding).
    padded = [v.lstrip("-") for v in values if v.lstrip("-").startswith("0")]
    if padded:
        return len(padded[0])
    return min(len(v.lstrip("-")) for v in values)


def _build_template(static_parts, numbers, frame_idx, udim_idx, padding):
    out = []
    for idx, static in enumerate(static_parts):
        out.append(static.replace("{", "{{").replace("}", "}}"))
        if idx >= len(numbers):
            continue
        if idx == frame_idx:
            out.append(f"{{frame:0>{padding}}}")
        elif idx == udim_idx:
            out.append("{udim}")
        else:
            out.append(numbers[idx])
    return "".join(out)


def _padding_from_template(template: str, key: str) -> Optional[int]:
    match = re.search(r"\{" + key + r":0>(\d+)\}", template)
    return int(match.group(1)) if match else None


def _last_udim_in_name(name: str) -> Optional[int]:
    for value in reversed(_split_digits(name)[1]):
        if int(value) in _UDIM_RANGE:
            return int(value)
    return None


def _unique(values) -> list[int]:
    return sorted({v for v in values if v is not None})
