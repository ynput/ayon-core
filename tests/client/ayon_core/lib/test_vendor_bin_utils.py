"""Tests for ayon_core.lib.vendor_bin_utils."""
from __future__ import annotations

import logging
import os
import platform
import stat
import sys
import tempfile
import unittest
from unittest import mock

from ayon_core.lib import vendor_bin_utils


class FindExecutableWithDirectory(unittest.TestCase):
    """Executable path with directory is not looked up in PATH."""

    def setUp(self):
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        self.exe_dir = os.path.join(tmpdir.name, "app")
        self.path_dir = os.path.join(tmpdir.name, "bin")
        os.makedirs(self.exe_dir)
        os.makedirs(self.path_dir)
        self._create_executable(os.path.join(self.path_dir, "tool"))
        patcher = mock.patch.dict(os.environ, {"PATH": self.path_dir})
        patcher.start()
        self.addCleanup(patcher.stop)

    def _create_executable(self, filepath):
        with open(filepath, "w"):
            pass
        os.chmod(filepath, os.stat(filepath).st_mode | stat.S_IXUSR)

    def test_missing_executable_does_not_list_path(self):
        with mock.patch.object(
            vendor_bin_utils.os, "listdir", wraps=os.listdir
        ) as listdir:
            result = vendor_bin_utils.find_executable(
                os.path.join(self.exe_dir, "tool")
            )
        self.assertIsNone(result)
        listdir.assert_called_once_with(self.exe_dir)

    def test_finds_executable_without_extension(self):
        ext = ".exe" if platform.system().lower() == "windows" else ".sh"
        filepath = os.path.join(self.exe_dir, f"tool{ext}")
        self._create_executable(filepath)
        result = vendor_bin_utils.find_executable(
            os.path.join(self.exe_dir, "tool")
        )
        self.assertEqual(result, filepath)


class IsOiioSupportedCache(unittest.TestCase):
    """`is_oiio_supported` validates the executable once per process."""

    def setUp(self):
        vendor_bin_utils.is_oiio_supported.cache_clear()
        self.addCleanup(vendor_bin_utils.is_oiio_supported.cache_clear)
        patcher = mock.patch.object(
            vendor_bin_utils,
            "get_oiio_tool_args",
            return_value=["oiiotool"],
        )
        self.get_args = patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(
            vendor_bin_utils,
            "_oiio_executable_validation",
            return_value=True,
        )
        self.validation = patcher.start()
        self.addCleanup(patcher.stop)

    def test_validates_once(self):
        for _ in range(5):
            self.assertTrue(vendor_bin_utils.is_oiio_supported())
        self.validation.assert_called_once_with(["oiiotool"])

    def test_failed_validation_is_cached(self):
        self.validation.return_value = False
        self.assertFalse(vendor_bin_utils.is_oiio_supported())
        self.assertFalse(vendor_bin_utils.is_oiio_supported())
        self.validation.assert_called_once()

    def test_tool_not_found_is_cached(self):
        self.get_args.side_effect = vendor_bin_utils.ToolNotFoundError()
        self.assertFalse(vendor_bin_utils.is_oiio_supported())
        self.assertFalse(vendor_bin_utils.is_oiio_supported())
        self.get_args.assert_called_once()
        self.validation.assert_not_called()

    def test_cache_clear_validates_again(self):
        vendor_bin_utils.is_oiio_supported()
        vendor_bin_utils.is_oiio_supported.cache_clear()
        vendor_bin_utils.is_oiio_supported()
        self.assertEqual(self.validation.call_count, 2)


class CheckArgsReturncode(unittest.TestCase):
    """Validation logs why a tool can't be used."""

    def test_valid_tool_does_not_warn(self):
        with self.assertNoLogs("Vendor utils", logging.WARNING):
            self.assertTrue(
                vendor_bin_utils._check_args_returncode(
                    [sys.executable, "-c", "pass"]
                )
            )

    def test_missing_tool_logs_reason(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tool_path = os.path.join(tmpdir, "ffprobe")
            with self.assertLogs("Vendor utils", logging.WARNING) as logs:
                self.assertFalse(
                    vendor_bin_utils._check_args_returncode([tool_path])
                )
        self.assertEqual(len(logs.output), 1)
        self.assertIn("Failed to run", logs.output[0])
        self.assertIn(repr(tool_path), logs.output[0])

    def test_failing_tool_logs_return_code_and_output(self):
        code = (
            "import sys;"
            "print('help text');"
            "sys.stderr.write('\\n'.join(f'line {i}' for i in range(10)));"
            "sys.exit(3)"
        )
        with self.assertLogs("Vendor utils", logging.WARNING) as logs:
            self.assertFalse(
                vendor_bin_utils._check_args_returncode(
                    [sys.executable, "-c", code]
                )
            )
        self.assertEqual(len(logs.records), 1)
        header, output = logs.records[0].getMessage().split("\n", 1)
        self.assertIn("return code 3", header)
        self.assertEqual(
            output.splitlines(), [f"line {i}" for i in range(5, 10)]
        )


class ToolFailsToRun(unittest.TestCase):
    """A tool that exists but can't run is rejected with its reason."""

    def setUp(self):
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        self.tool_dir = os.path.join(tmpdir.name, "tools")
        empty_dir = os.path.join(tmpdir.name, "empty")
        os.makedirs(self.tool_dir)
        os.makedirs(empty_dir)
        for patcher in (
            mock.patch.dict(
                os.environ,
                {
                    "AYON_FFMPEG_PATHS": self.tool_dir,
                    "AYON_OIIO_PATHS": self.tool_dir,
                    "PATH": empty_dir,
                },
            ),
            mock.patch.dict(
                vendor_bin_utils.CachedToolPaths._cached_paths, clear=True
            ),
            mock.patch.object(
                vendor_bin_utils,
                "_get_ayon_ffmpeg_tool_args",
                return_value=None,
            ),
            mock.patch.object(
                vendor_bin_utils,
                "_get_ayon_oiio_tool_args",
                return_value=None,
            ),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _create_tool(self, name, exit_code, error=""):
        if platform.system().lower() == "windows":
            filepath = os.path.join(self.tool_dir, f"{name}.bat")
            lines = ["@echo off", f"exit /b {exit_code}"]
            if error:
                lines.insert(1, f"echo {error} 1>&2")
        else:
            filepath = os.path.join(self.tool_dir, name)
            lines = ["#!/bin/sh", f"exit {exit_code}"]
            if error:
                lines.insert(1, f"echo '{error}' >&2")
        with open(filepath, "w") as stream:
            stream.write("\n".join(lines) + "\n")
        os.chmod(filepath, os.stat(filepath).st_mode | stat.S_IXUSR)
        return filepath

    def test_failing_tool_logs_reason(self):
        error = "/lib64/libm.so.6: version GLIBC_2.29 not found"
        self._create_tool("ffprobe", 1, error)
        with self.assertLogs("Vendor utils", logging.WARNING) as logs:
            with self.assertRaises(vendor_bin_utils.ToolNotFoundError) as cm:
                vendor_bin_utils.get_ffmpeg_tool_args("ffprobe")
        self.assertIn(
            "FFmpeg 'ffprobe' tool not found or failed to run",
            str(cm.exception),
        )
        self.assertEqual(len(logs.records), 1)
        message = logs.records[0].getMessage()
        self.assertIn("return code 1", message)
        self.assertIn(error, message)

    def test_working_tool_is_used(self):
        filepath = self._create_tool("ffprobe", 0, "banner")
        with self.assertNoLogs("Vendor utils", logging.WARNING):
            args = vendor_bin_utils.get_ffmpeg_tool_args("ffprobe", "-v")
        self.assertEqual(args, [filepath, "-v"])

    def test_missing_oiio_tool_message(self):
        with self.assertRaises(vendor_bin_utils.ToolNotFoundError) as cm:
            vendor_bin_utils.get_oiio_tool_args("oiiotool")
        self.assertIn(
            "OIIO 'oiiotool' tool not found or failed to run",
            str(cm.exception),
        )
