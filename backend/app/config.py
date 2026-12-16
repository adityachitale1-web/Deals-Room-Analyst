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

    # ---- the active deal: a folder with deal.yaml, dataroom/, and optionally meetings/ and seller_responses/.
    # The bundled sample is data/; deals created in the app live under work_dir/deals/<id>/input/.
    deal_dir_override: str = ""  # env DEAL_DIR_OVERRIDE pins one deal (tests, scripts)

    @property
    def deal_dir(self) -> Path:
        if self.deal_dir_override:
            return Path(self.deal_dir_override)
        pointer = self.work_dir / "active_deal.txt"
        if pointer.exists():
            p = Path(pointer.read_text().strip())
            if (p / "deal.yaml").exists():
                return p
        return self.data_dir

    @property
    def deal_id(self) -> str:
        return _deal_id(str(self.deal_dir / "deal.yaml"))

    @property
    def deal_work_dir(self) -> Path:
        """Generated files for the active deal (index, deal map, seller uploads)."""
        return self.work_dir / "deals" / self.deal_id

    @property
    def dataroom_dir(self) -> Path:
        return self.deal_dir / "dataroom"

    @property
    def uploads_dir(self) -> Path:
        """Documents the seller sends in answer to the Q&A tracker, filed by the Librarian."""
        return self.deal_work_dir / "uploads"

    @property
    def seller_responses_dir(self) -> Path:
        return self.deal_dir / "seller_responses"

    @property
    def meetings_dir(self) -> Path:
        return self.deal_dir / "meetings"

    @property
    def vdr_db(self) -> Path:
        return self.deal_work_dir / "vdr.duckdb"

    @property
    def memory_db(self) -> Path:
        return self.work_dir / "deal_memory.duckdb"

    @property
    def llm_enabled(self) -> bool:
        return bool(self.openai_api_key)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


@lru_cache(maxsize=32)
def _deal_id(path: str) -> str:
    import yaml

    p = Path(path)
    return str((yaml.safe_load(p.read_text()) or {}).get("deal_id") or p.parent.name) if p.exists() else "default"
