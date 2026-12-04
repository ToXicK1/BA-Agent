"""Schema upgrades at startup. PostgreSQL uses an advisory lock so API and worker can start together."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import text

from app.database.session import get_engine

ROOT = Path(__file__).resolve().parents[2]


def alembic_config() -> Config:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    return config


def upgrade() -> None:
    engine = get_engine()
    if engine.dialect.name == "postgresql":
        with engine.connect() as lock:
            lock.execute(text("SELECT pg_advisory_lock(727001)"))
            try:
                command.upgrade(alembic_config(), "head")
            finally:
                lock.execute(text("SELECT pg_advisory_unlock(727001)"))
    else:
        command.upgrade(alembic_config(), "head")


if __name__ == "__main__":
    upgrade()
