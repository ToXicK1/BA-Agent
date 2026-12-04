from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="BIP_", env_file=(REPO_ROOT / ".env", ".env"), extra="ignore"
    )

    environment: str = "development"
    database_url: str = "sqlite:///./data/bip.db"
    encryption_key: str = ""
    data_dir: Path = Path("./data")
    config_root: Path = REPO_ROOT
    frontend_dist: Path = REPO_ROOT / "frontend" / "dist"
    embedded_worker: bool = True
    allowed_origins: str = "http://localhost:5273,http://127.0.0.1:5273"
    cookie_secure: bool = False
    session_hours: int = 12
    max_upload_mb: int = 25
    # Allows LLM base URLs on private networks (a local model server). Search results never may.
    allow_private_llm_hosts: bool = True
    trust_proxy_headers: bool = False

    @property
    def origins(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    def resolved_database_url(self) -> str:
        """Relative SQLite paths are anchored to the repository, not the working directory."""
        prefix = "sqlite:///"
        if self.database_url.startswith(prefix) and not self.database_url.startswith("sqlite:////"):
            raw = self.database_url[len(prefix):]
            if raw and raw != ":memory:" and not Path(raw).is_absolute():
                return prefix + (REPO_ROOT / raw).resolve().as_posix()
        return self.database_url

    def resolved_data_dir(self) -> Path:
        path = self.data_dir if self.data_dir.is_absolute() else REPO_ROOT / self.data_dir
        path.mkdir(parents=True, exist_ok=True)
        return path.resolve()


@lru_cache
def get_settings() -> Settings:
    return Settings()
