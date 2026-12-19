"""Settings, read from environment variables or backend/.env.

Every setting has a sensible default so the app runs with zero configuration.
Without ANTHROPIC_API_KEY (or OPENAI_API_KEY) the agents run in "offline mode": the analysis is still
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

    # Model provider: Anthropic (Claude) is used when ANTHROPIC_API_KEY is set; OpenAI is the fallback option.
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-opus-5-5"
    anthropic_effort: str = "medium"  # low | medium | high | xhigh | max
    # Cheaper model for simple steps (search-query rewording, question routing, document classification).
    # Set to the main model's name to use one model everywhere.
    anthropic_light_model: str = "claude-haiku-5-5"
    # Spend guard: once the day's model cost (UTC) reaches this, every agent falls back to its built-in rules.
    daily_budget_usd: float = 3.0
    openai_api_key: str = ""
    openai_model_name: str = "gpt-5.4"
    llm_timeout_s: float = 120.0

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
    # Local embedding model for meaning-based search (model2vec, CPU only). Empty string = LSA vectors only.
    embedding_model: str = "minishlab/potion-base-8M"
    require_approval: bool = True     # a person must approve the IC memo before the review is final (LangGraph interrupt)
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
        return bool(self.anthropic_api_key or self.openai_api_key)

    @property
    def llm_provider(self) -> str:
        if self.anthropic_api_key:
            return "anthropic"
        return "openai" if self.openai_api_key else ""

    @property
    def llm_model(self) -> str:
        return {"anthropic": self.anthropic_model, "openai": self.openai_model_name}.get(self.llm_provider, "")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


@lru_cache(maxsize=32)
def _deal_id(path: str) -> str:
    import yaml

    p = Path(path)
    return str((yaml.safe_load(p.read_text()) or {}).get("deal_id") or p.parent.name) if p.exists() else "default"
