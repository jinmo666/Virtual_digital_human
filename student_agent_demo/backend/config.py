"""Application settings loaded from local .env (with optional dev fallback and VLM vision support)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_ROOT = Path(__file__).resolve().parent
DATA_DIR = BACKEND_ROOT / "data"

VISION_MODEL_HINTS = ("vision", "-vl", "vl-", "gpt-4o", "gpt-4.1", "gemini", "claude-3", "claude-sonnet", "seed-1-6")


def _parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip("\"'")
        if k:
            values[k] = v
    return values


def _looks_like_vision_model(model_name: str) -> bool:
    low = (model_name or "").lower()
    return any(hint in low for hint in VISION_MODEL_HINTS)


@dataclass(frozen=True)
class Settings:
    host: str
    port: int
    database_url: str
    teacher_demo_url: str
    llm_base_url: str
    llm_model: str
    llm_api_key: str
    llm_source: str  # "local_env" | "shared_teacher_env" | "offline_simulator"
    speaker_base_url: str
    speaker_model: str
    speaker_api_key: str
    vision_base_url: str = ""
    vision_model: str = ""
    vision_api_key: str = ""
    vision_ready: bool = False


def load_settings() -> Settings:
    local_env = _parse_env_file(PROJECT_ROOT / ".env")

    def get_val(name: str, default: str = "") -> str:
        return (os.getenv(name) or local_env.get(name) or default).strip()

    allow_shared = get_val("ALLOW_SHARED_TEACHER_ENV", "true").lower() in ("1", "true", "yes")

    llm_base_url = get_val("LLM_BASE_URL") or get_val("LINKAPI_BASE_URL")
    llm_model = get_val("LLM_MODEL") or get_val("LINKAPI_MODEL")
    llm_api_key = get_val("LLM_API_KEY") or get_val("LINKAPI_API_KEY")
    llm_source = "local_env" if llm_api_key and not llm_api_key.startswith("your_") else "offline_simulator"

    if llm_source == "offline_simulator" and allow_shared:
        shared_path = PROJECT_ROOT.parent / "Virtual_digital_human" / ".env"
        shared_env = _parse_env_file(shared_path)
        shared_key = shared_env.get("LINKAPI_API_KEY", "").strip()
        if shared_key and not shared_key.startswith("your_"):
            llm_api_key = shared_key
            llm_base_url = llm_base_url or shared_env.get("LINKAPI_BASE_URL", "https://api.deepseek.com/v1").strip()
            llm_model = llm_model or shared_env.get("LINKAPI_MODEL", "deepseek-chat").strip()
            llm_source = "shared_teacher_env"

    llm_base_url = (llm_base_url or "https://api.deepseek.com/v1").rstrip("/")
    llm_model = llm_model or "deepseek-chat"

    speaker_base_url = (get_val("SPEAKER_LLM_BASE_URL") or llm_base_url).rstrip("/")
    speaker_model = get_val("SPEAKER_LLM_MODEL") or llm_model
    speaker_api_key = get_val("SPEAKER_LLM_API_KEY") or llm_api_key

    # Optional dedicated Vision LLM (or auto-enabled when primary LLM_MODEL is multimodal)
    explicit_vision_model = get_val("VISION_LLM_MODEL")
    explicit_vision_key = get_val("VISION_LLM_API_KEY")
    explicit_vision_url = get_val("VISION_LLM_BASE_URL")

    if explicit_vision_model and (explicit_vision_key or llm_api_key):
        vision_model = explicit_vision_model
        vision_api_key = explicit_vision_key or llm_api_key
        vision_base_url = (explicit_vision_url or llm_base_url).rstrip("/")
        vision_ready = bool(vision_api_key and not vision_api_key.startswith("your_"))
    elif llm_api_key and not llm_api_key.startswith("your_") and _looks_like_vision_model(llm_model):
        vision_model = llm_model
        vision_api_key = llm_api_key
        vision_base_url = llm_base_url
        vision_ready = True
    else:
        vision_model = ""
        vision_api_key = ""
        vision_base_url = ""
        vision_ready = False

    db_url = get_val("DATABASE_URL", f"sqlite:///{(PROJECT_ROOT / 'student_agent_demo.db').as_posix()}")

    return Settings(
        host=get_val("HOST", "127.0.0.1"),
        port=int(get_val("PORT", "8001")),
        database_url=db_url,
        teacher_demo_url=get_val("TEACHER_DEMO_URL", "http://127.0.0.1:8000").rstrip("/"),
        llm_base_url=llm_base_url,
        llm_model=llm_model,
        llm_api_key=llm_api_key,
        llm_source=llm_source,
        speaker_base_url=speaker_base_url,
        speaker_model=speaker_model,
        speaker_api_key=speaker_api_key,
        vision_base_url=vision_base_url,
        vision_model=vision_model,
        vision_api_key=vision_api_key,
        vision_ready=vision_ready,
    )
