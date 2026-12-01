"""Tests for 'ayon_core.lib.ayon_info'."""
from __future__ import annotations

import sys

import pytest

from ayon_core.lib import ayon_info


def _create_dist_info(dirpath, name, version):
    dist_info = dirpath / f"{name}-{version}.dist-info"
    dist_info.mkdir(parents=True)
    (dist_info / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"
    )


@pytest.mark.unit
def test_get_dependency_package_info(monkeypatch, tmp_path):
    """Package in 'sys.path' is reported with its python packages."""
    dependencies_dir = tmp_path / "dependency_packages"
    package_path = (
        dependencies_dir / "ayon_2601010000_windows.zip" / "dependencies"
    )
    _create_dist_info(package_path, "speedcopy", "2.2.1")
    _create_dist_info(package_path, "Clique", "1.6.1")
    monkeypatch.setenv("AYON_DEPENDENCIES_DIR", str(dependencies_dir))
    monkeypatch.setattr(sys, "path", [str(tmp_path), str(package_path)])

    info = ayon_info.get_dependency_package_info()

    assert info == {
        "name": "ayon_2601010000_windows.zip",
        "path": str(package_path),
        "packages": {"Clique": "1.6.1", "speedcopy": "2.2.1"},
    }


@pytest.mark.unit
@pytest.mark.parametrize(
    "user_data, expected_level",
    [
        ({}, "user"),
        ({"isManager": True}, "manager"),
        ({"isService": True, "apiKey": "secret"}, "service"),
        ({"isAdmin": True, "isManager": True}, "admin"),
    ],
)
def test_get_ayon_user_info(monkeypatch, user_data, expected_level):
    """Level matches Settings > Users and user data is not exposed."""
    monkeypatch.setattr(
        ayon_info.ayon_api,
        "get_user",
        lambda: {
            "name": "jdoe",
            "attrib": {"fullName": "John Doe"},
            "data": user_data,
        },
    )

    assert ayon_info.get_ayon_user_info() == {
        "name": "jdoe",
        "full_name": "John Doe",
        "level": expected_level,
    }


@pytest.mark.unit
def test_get_dependency_package_info_without_package(monkeypatch, tmp_path):
    """No dependency package in 'sys.path' returns None."""
    monkeypatch.setenv("AYON_DEPENDENCIES_DIR", str(tmp_path))
    monkeypatch.setattr(sys, "path", [str(tmp_path / "other")])

    assert ayon_info.get_dependency_package_info() is None
