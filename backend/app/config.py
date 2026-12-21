"""Settings, read from environment variables or backend/.env.

Every setting has a sensible default so the app runs with zero configuration.
Without ANTHROPIC_API_KEY (or OPENAI_API_KEY) the agents run in "offline mode": the analysis is still
real (SQL over the data room, document search, Red Team checks) but the
narrative text comes from templates instead of an LLM.
"""
from __future__ import annotations

import contextvars
import threading
from functools import lru_cache, wraps
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]

# The deal this request works on. Each browser session (and each review it starts) sets its own, so two users can
# work on different deals at once; scripts and tests fall back to the pointer file in work_dir.
_ACTIVE_DEAL_DIR: contextvars.ContextVar[str | None] = contextvars.ContextVar("active_deal_dir", default=None)


def set_active_deal_dir(path: str | Path | None) -> None:
    _ACTIVE_DEAL_DIR.set(str(path) if path else None)


def deal_cache(maxsize: int = 8):
    """Like lru_cache, but keyed by the active deal as well, so one session's deal never leaks into another's."""
    def deco(fn):
        cache: dict = {}
        lock = threading.Lock()

        @wraps(fn)
        def wrapper(*args):
            key = (str(get_settings().deal_dir), args)
            with lock:
                if key in cache:
                    return cache[key]
            val = fn(*args)
            with lock:
                if len(cache) >= maxsize:
                    cache.pop(next(iter(cache)))
                cache[key] = val
            return val

        def cache_clear():
            with lock:
                cache.clear()

        wrapper.cache_clear = cache_clear
        return wrapper
    return deco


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

    # ---- accounts, storage and data handling
    signup_code: str = ""            # if set, creating a firm workspace needs this code
    retention_days: int = 0          # firm deals older than this are deleted automatically; 0 = keep until deleted
    guest_retention_hours: int = 24  # deals uploaded on the guest route are deleted after this
    session_idle_minutes: int = 30   # a signed-in user is signed out after this long without activity
    max_concurrent_reviews: int = 2  # full reviews running at once on this server; more wait for a free slot
    max_concurrent_asks: int = 4     # questions being answered at once; more queue for a few seconds
    sample_rerun_minutes: int = 20   # a shared sample deal can be re-reviewed at most this often
    lockout_failures: int = 5        # wrong passwords in a row before an account is locked for lockout_minutes
    lockout_minutes: int = 15
    # Permanent storage: an S3-compatible bucket (Cloudflare R2 by default). Files are encrypted before upload.
    r2_account_id: str = ""
    r2_access_key_id: str = ""
    r2_secret_access_key: str = ""
    r2_bucket: str = ""
    r2_jurisdiction: str = ""        # "eu" for an EU-jurisdiction bucket, "fedramp" or empty
    r2_endpoint: str = ""            # any other S3-compatible endpoint (overrides the R2 account URL)
    data_encryption_passphrase: str = ""
    # LangSmith traces keep the shape of each run (steps, timing, cost) but not the document text or answers,
    # unless this is switched on for test data.
    trace_document_text: bool = False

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
        session = _ACTIVE_DEAL_DIR.get()
        if session and (Path(session) / "deal.yaml").exists():
            return Path(session)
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
