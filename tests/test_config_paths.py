from pathlib import Path

import src.config as config


def test_relative_database_path_resolves_from_project_root(monkeypatch, tmp_path):
    monkeypatch.chdir(config.PROJECT_ROOT / "src")

    resolved = Path(config.resolve_project_path("db.sqlite3"))

    assert resolved == config.PROJECT_ROOT / "db.sqlite3"


def test_absolute_database_path_is_preserved(tmp_path):
    db_path = tmp_path / "db.sqlite3"

    assert Path(config.resolve_project_path(str(db_path))) == db_path


def test_posix_absolute_database_path_is_preserved():
    assert config.resolve_project_path("/data/db.sqlite3") == "/data/db.sqlite3"
