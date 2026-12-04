import importlib.util
from pathlib import Path

import pytest
from app.database import session as dbsession
from conftest import PG_URL, add

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(bool(PG_URL), reason="SQLite backup script")
def test_backup_and_restore(client, project, tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("backup", ROOT / "scripts" / "backup.py")
    backup = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(backup)
    monkeypatch.setattr(backup, "ROOT", tmp_path)
    uploads = tmp_path / "data" / "uploads"
    monkeypatch.setattr(backup, "paths", lambda: (tmp_path / "test.db", uploads))
    pid = project["id"]
    add(client, pid, "requirement", title="Kept", description="x")
    client.ok("POST", f"/projects/{pid}/source-documents", files={"file": ("a.txt", b"hello there")})
    stored = next(uploads.rglob("*.bin"))
    archive = backup.create(tmp_path / "backups")
    add(client, pid, "requirement", title="Added later", description="x")
    stored.unlink()
    dbsession.get_engine().dispose()
    backup.restore(archive, yes=True)
    dbsession.configure(f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    assert [r["title"] for r in client.get_(f"/projects/{pid}/records/requirement")["items"]] == ["Kept"] and stored.read_bytes() == b"hello there"
