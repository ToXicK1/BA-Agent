"""Back up and restore the local (SQLite) installation: database and uploaded files in one zip.

    uv run --project backend python scripts/backup.py create
    uv run --project backend python scripts/backup.py restore backups/<file>.zip

The encryption key in .env is not included. Keep a separate copy of it.
For Docker use scripts/backup-docker.sh.
"""

import argparse
import os
import shutil
import sqlite3
import sys
import tempfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.config import get_settings  # noqa: E402


def paths() -> tuple[Path, Path]:
    url = get_settings().resolved_database_url()
    if not url.startswith("sqlite:///"):
        sys.exit("This script is for SQLite. Use scripts/backup-docker.sh for PostgreSQL.")
    return Path(url.removeprefix("sqlite:///")), get_settings().resolved_data_dir() / "uploads"


def create(folder: Path) -> Path:
    database, uploads = paths()
    if not database.exists():
        sys.exit(f"No database at {database}")
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"bip-{datetime.now(UTC):%Y%m%d-%H%M%S}.zip"
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "bip.db"
        source, destination = sqlite3.connect(database), sqlite3.connect(copy)
        source.backup(destination)  # consistent even while the app is running
        destination.close()
        source.close()
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(copy, "bip.db")
            for f in uploads.rglob("*") if uploads.exists() else []:
                if f.is_file():
                    z.write(f, f"uploads/{f.relative_to(uploads).as_posix()}")
    print(f"Created {target}")
    return target


def restore(archive: Path, yes: bool) -> None:
    database, uploads = paths()
    with tempfile.TemporaryDirectory() as tmp:
        with zipfile.ZipFile(archive) as z:
            if z.testzip() or "bip.db" not in z.namelist():
                sys.exit("This is not a valid backup.")
            z.extractall(tmp)
        check = sqlite3.connect(Path(tmp) / "bip.db")
        healthy = check.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        check.close()
        if not healthy:
            sys.exit("The database in this backup is damaged. Nothing was changed.")
        if not yes and input("Stop the app first. Replace the current data? Type yes: ") != "yes":
            sys.exit("Nothing was changed.")
        if database.exists():
            print("Saving the current state first:")
            create(ROOT / "backups")
        database.parent.mkdir(parents=True, exist_ok=True)
        for suffix in ("-wal", "-shm"):
            Path(f"{database}{suffix}").unlink(missing_ok=True)
        fresh = Path(f"{database}.restoring")
        shutil.copy(Path(tmp) / "bip.db", fresh)
        os.replace(fresh, database)
        shutil.rmtree(uploads, ignore_errors=True)
        if (Path(tmp) / "uploads").exists():
            shutil.copytree(Path(tmp) / "uploads", uploads)
    print("Restored. Start the app again.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("create").add_argument("--folder", type=Path, default=ROOT / "backups")
    r = commands.add_parser("restore")
    r.add_argument("archive", type=Path)
    r.add_argument("--yes", action="store_true")
    a = parser.parse_args()
    create(a.folder) if a.command == "create" else restore(a.archive, a.yes)
