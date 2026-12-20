"""Turso optional extra and per-machine remote.json configuration."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from conftest import SRC

from orchestra.canon.backend import open_backend
from orchestra.canon.errors import StoreError
from orchestra.canon.remote import TursoRemoteConfig, load_remote_config
from orchestra.canon.sqlite_backend import SqliteBackend

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib


def _write_remote(data_root: Path, payload: object) -> Path:
    path = data_root / "remote.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_pyproject_turso_extra_and_default_local_backend(project, repo: Path) -> None:
    data = tomllib.loads((SRC / "pyproject.toml").read_text(encoding="utf-8"))
    project_table = data["project"]
    assert all(
        "libsql" not in dep.lower() and "turso" not in dep.lower()
        for dep in project_table["dependencies"]
    )
    extras = project_table["optional-dependencies"]
    assert extras["turso"] == ["libsql"]

    store_root = repo / ".canon"
    assert not (store_root / "remote.json").exists()
    backend = open_backend(store_root)
    assert isinstance(backend, SqliteBackend)
    assert "libsql" not in sys.modules
    assert project.store_path == store_root


def test_load_remote_config_valid_sources(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert load_remote_config(tmp_path) is None

    monkeypatch.setenv("CANON_TURSO_AUTH_TOKEN", "default-token")
    default_path = _write_remote(
        tmp_path,
        {"backend": "turso", "sync_url": "libsql://example.turso.io"},
    )
    loaded = load_remote_config(tmp_path)
    assert loaded == TursoRemoteConfig(
        sync_url="libsql://example.turso.io",
        auth_token="default-token",
        config_path=default_path,
    )

    monkeypatch.setenv("CUSTOM_TURSO_TOKEN", "custom-token")
    _write_remote(
        tmp_path,
        {
            "backend": "turso",
            "sync_url": "https://example.turso.io",
            "auth_token_env": "CUSTOM_TURSO_TOKEN",
        },
    )
    custom = load_remote_config(tmp_path)
    assert custom is not None
    assert custom.auth_token == "custom-token"
    assert custom.sync_url == "https://example.turso.io"

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    home_token = home / "turso-token"
    home_token.write_text("home-token  \n", encoding="utf-8")
    _write_remote(
        tmp_path,
        {
            "backend": "turso",
            "sync_url": "http://127.0.0.1:8080",
            "auth_token_file": "~/turso-token",
        },
    )
    from_file = load_remote_config(tmp_path)
    assert from_file is not None
    assert from_file.auth_token == "home-token"
    assert from_file.sync_url == "http://127.0.0.1:8080"

    monkeypatch.delenv("CANON_TURSO_AUTH_TOKEN", raising=False)
    _write_remote(tmp_path, {"backend": "turso", "sync_url": "libsql://example.turso.io"})
    optional = load_remote_config(tmp_path, require_token=False)
    assert optional is not None
    assert optional.auth_token == ""
    assert optional.sync_url == "libsql://example.turso.io"


def test_load_remote_config_rejects_invalid_and_missing_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CANON_TURSO_AUTH_TOKEN", "present-token")
    invalid_payloads: list[tuple[object, str]] = [
        ("{", "malformed JSON"),
        (["turso"], "JSON object"),
        ({"backend": "turso", "sync_url": "libsql://example.turso.io", "extra": 1}, "unknown keys"),
        (
            {
                "backend": "turso",
                "sync_url": "libsql://example.turso.io",
                "auth_token": "inline",
            },
            "unknown keys",
        ),
        (
            {
                "backend": "turso",
                "sync_url": "libsql://example.turso.io",
                "auth_token_env": "CANON_TURSO_AUTH_TOKEN",
                "auth_token_file": "token.txt",
            },
            "both auth_token_env and auth_token_file",
        ),
        (
            {
                "backend": "turso",
                "sync_url": "libsql://example.turso.io",
                "auth_token_env": "CANON_TURSO_AUTH_TOKEN",
                "auth_token_file": None,
            },
            "both auth_token_env and auth_token_file",
        ),
        (
            {"backend": "turso", "sync_url": "libsql://example.turso.io", "auth_token_env": None},
            "auth_token_env must be a non-empty string",
        ),
        ({"backend": "sqlite", "sync_url": "libsql://example.turso.io"}, "unknown remote backend"),
        ({"sync_url": "libsql://example.turso.io"}, "unknown remote backend"),
        ({"backend": "turso"}, "sync_url"),
        ({"backend": "turso", "sync_url": "ftp://example.turso.io"}, "sync_url"),
        ({"backend": "turso", "sync_url": "libsql://"}, "sync_url"),
        ({"backend": "turso", "sync_url": "https://"}, "sync_url"),
        ({"backend": "turso", "sync_url": "https://["}, "sync_url"),
        ({"backend": "turso", "sync_url": "https://not a host"}, "whitespace"),
    ]
    path = tmp_path / "remote.json"
    for payload, match in invalid_payloads:
        if isinstance(payload, str):
            path.write_text(payload, encoding="utf-8")
        else:
            path.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(StoreError, match=match):
            load_remote_config(tmp_path)

    monkeypatch.delenv("CANON_TURSO_AUTH_TOKEN", raising=False)
    _write_remote(tmp_path, {"backend": "turso", "sync_url": "libsql://example.turso.io"})
    with pytest.raises(StoreError, match="missing Turso auth token"):
        load_remote_config(tmp_path)

    monkeypatch.setenv("CANON_TURSO_AUTH_TOKEN", "")
    with pytest.raises(StoreError, match="missing Turso auth token"):
        load_remote_config(tmp_path)

    monkeypatch.setenv("NAMED_TURSO_TOKEN", "")
    _write_remote(
        tmp_path,
        {
            "backend": "turso",
            "sync_url": "libsql://example.turso.io",
            "auth_token_env": "NAMED_TURSO_TOKEN",
        },
    )
    with pytest.raises(StoreError, match="missing Turso auth token"):
        load_remote_config(tmp_path)

    missing_file = tmp_path / "missing-token.txt"
    _write_remote(
        tmp_path,
        {
            "backend": "turso",
            "sync_url": "libsql://example.turso.io",
            "auth_token_file": str(missing_file),
        },
    )
    with pytest.raises(StoreError, match="cannot read auth_token_file"):
        load_remote_config(tmp_path)

    empty_file = tmp_path / "empty-token.txt"
    empty_file.write_text("  \n", encoding="utf-8")
    _write_remote(
        tmp_path,
        {
            "backend": "turso",
            "sync_url": "libsql://example.turso.io",
            "auth_token_file": str(empty_file),
        },
    )
    with pytest.raises(StoreError, match="empty Turso auth token"):
        load_remote_config(tmp_path)


def test_load_remote_config_reports_symlink_loop(tmp_path: Path) -> None:
    path = tmp_path / "remote.json"
    path.symlink_to(path.name)
    with pytest.raises(StoreError, match="cannot read remote config"):
        load_remote_config(tmp_path)


def test_load_remote_config_reports_dangling_symlink(tmp_path: Path) -> None:
    path = tmp_path / "remote.json"
    path.symlink_to(tmp_path / "missing-target.json")
    with pytest.raises(StoreError, match="cannot read remote config"):
        load_remote_config(tmp_path)


def test_load_remote_config_fails_when_pending_marker_exists_without_remote_json(
    tmp_path: Path,
) -> None:
    (tmp_path / ".turso-sync-pending").touch()
    with pytest.raises(StoreError, match="missing remote config"):
        load_remote_config(tmp_path)
