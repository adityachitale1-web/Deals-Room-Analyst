"""Settings, read from environment variables or backend/.env.

Every setting has a sensible default so the app runs with zero configuration.
Without OPENAI_API_KEY the agents run in "offline mode": the analysis is still
real (SQL over the data room, document search, Red Team checks) but the
narrative text comes from templates instead of an LLM.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", case_sensitive=False, extra="ignore")

    openai_api_key: str = ""
    openai_model_name: str = "gpt-5.4"
    llm_timeout_s: float = 60.0

    langfuse_host: str | None = None
    langfuse_public_key: str | None = None
    langfuse_secret_key: str | None = None

    neo4j_uri: str = ""
    neo4j_username: str = "neo4j"
    neo4j_password: str = ""
    neo4j_database: str = ""  # optional; Aura uses the instance id

    data_dir: Path = REPO_ROOT / "data"
    work_dir: Path = REPO_ROOT / ".work"  # generated DuckDB files live here (git-ignored)

    # Loop caps keep every run to a few minutes.
    max_rework_rounds: int = 2
    max_plan_rounds: int = 2
    # Small pause between agent steps so the live UI is watchable. 0 in tests.
    step_delay_s: float = 0.35

    @property
    def dataroom_dir(self) -> Path:
        return self.data_dir / "dataroom"

    @property
    def uploads_dir(self) -> Path:
        """Documents the seller sends in answer to the Q&A tracker, filed by the Librarian."""
        return self.work_dir / "uploads"

    @property
    def seller_responses_dir(self) -> Path:
        return self.data_dir / "seller_responses"

    @property
    def meetings_dir(self) -> Path:
        return self.data_dir / "meetings"

    @property
    def vdr_db(self) -> Path:
        return self.work_dir / "vdr.duckdb"

    @property
    def memory_db(self) -> Path:
        return self.work_dir / "deal_memory.duckdb"

    @property
    def llm_enabled(self) -> bool:
        return bool(self.openai_api_key)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
