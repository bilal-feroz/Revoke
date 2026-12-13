"""Runtime settings. Everything has a no-credentials default so synthetic mode just works."""
from __future__ import annotations

import os
import re
import secrets
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

# REVOKE's record in the Wellknown index (https://wellknown.network/agents/revoke). Public identifiers.
WELLKNOWN_AGENT_ID = "ag_khhwdygjbsfb"
WELLKNOWN_RECORD_URL = "https://wellknown.network/agents/revoke"
# The ownership proof Wellknown asked for, served at /.well-known/wellknown-verify.txt. Public by design.
WELLKNOWN_VERIFY = "wellknown-verify=wk-sJ9P-Z4llWeefzYPm_duLpuA"
_WELLKNOWN_VERIFY_RE = re.compile(r"^wellknown-verify=[A-Za-z0-9_\-]{8,80}$")


def _load_dotenv() -> None:
    """Minimal .env loader (KEY=VALUE lines). Existing environment variables win."""
    env_file = REPO_ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and value and key not in os.environ:
            os.environ[key] = value


@dataclass(frozen=True)
class Settings:
    db_path: Path
    host: str
    port: int
    receipt_secret: bytes
    demo_token: str | None
    mcp_token: str | None
    allowed_origins: tuple[str, ...]
    anthropic_api_key: str | None
    anthropic_auth_token: str | None
    llm_model: str
    sandcovery_api_key: str | None
    fixtures_dir: Path = field(default=REPO_ROOT / "fixtures")
    var_dir: Path = field(default=REPO_ROOT / "backend" / "var")
    frontend_dist: Path = field(default=REPO_ROOT / "frontend" / "dist")
    # True on a serverless host: read-only code directory, no local port, more than one instance possible.
    hosted: bool = False
    # A Postgres URL. When set, it replaces the SQLite file, and every server instance shares one store.
    database_url: str | None = field(default=None, repr=False)
    # Ed25519 seed (base64url, 32 bytes) for public receipts. Unset: derived from receipt_secret.
    signing_key: str | None = field(default=None, repr=False)
    wellknown_agent_id: str = WELLKNOWN_AGENT_ID
    wellknown_record_url: str = WELLKNOWN_RECORD_URL
    wellknown_verify: str | None = WELLKNOWN_VERIFY

    @property
    def mcp_url(self) -> str:
        return f"http://{self.host}:{self.port}/mcp"

    @property
    def llm_configured(self) -> bool:
        """True when the Anthropic SDK has an explicit credential to use. Values are never exposed."""
        return bool(self.anthropic_api_key or self.anthropic_auth_token)


def load_settings() -> Settings:
    _load_dotenv()
    hosted = (os.environ.get("REVOKE_HOSTED") or "").strip().lower() in ("1", "true", "yes")
    # A serverless host only lets us write to its temporary directory, and that is per instance.
    default_db = (Path(tempfile.gettempdir()) / "revoke" / "revoke.sqlite") if hosted else (REPO_ROOT / "backend" / "var" / "revoke.sqlite")
    db_path = Path(os.environ.get("REVOKE_DB_PATH") or default_db)
    database_url = os.environ.get("REVOKE_DATABASE_URL") or None
    if database_url is None and hosted:
        # The names a host's own Postgres add-on injects. Only read on the host, so a DATABASE_URL that
        # happens to be set in a developer's shell for some other project is never touched.
        database_url = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL") or None
    if not db_path.is_absolute():
        db_path = REPO_ROOT / db_path
    secret = os.environ.get("REVOKE_RECEIPT_SECRET") or secrets.token_hex(32)
    origins = os.environ.get("REVOKE_ALLOWED_ORIGINS") or "http://localhost:5173,http://127.0.0.1:5173"
    return Settings(
        db_path=db_path,
        host=os.environ.get("REVOKE_HOST", "127.0.0.1"),
        port=int(os.environ.get("REVOKE_PORT", "8000")),
        receipt_secret=secret.encode("utf-8"),
        demo_token=os.environ.get("REVOKE_DEMO_TOKEN") or None,
        mcp_token=os.environ.get("REVOKE_MCP_TOKEN") or None,
        allowed_origins=tuple(o.strip() for o in origins.split(",") if o.strip()),
        anthropic_api_key=os.environ.get("ANTHROPIC_API_KEY") or None,
        anthropic_auth_token=os.environ.get("ANTHROPIC_AUTH_TOKEN") or None,
        llm_model=os.environ.get("REVOKE_LLM_MODEL", "claude-opus-5-5"),
        sandcovery_api_key=os.environ.get("SANDCOVERY_API_KEY") or None,
        hosted=hosted,
        database_url=database_url,
        signing_key=os.environ.get("REVOKE_SIGNING_KEY") or None,
        wellknown_agent_id=os.environ.get("REVOKE_WELLKNOWN_AGENT_ID") or WELLKNOWN_AGENT_ID,
        wellknown_verify=_wellknown_verify(),
    )


def _wellknown_verify() -> str | None:
    value = (os.environ.get("REVOKE_WELLKNOWN_VERIFY") or WELLKNOWN_VERIFY).strip()
    if value.lower() == "off":
        return None
    return value if _WELLKNOWN_VERIFY_RE.match(value) else None
