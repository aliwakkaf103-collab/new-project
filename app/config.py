"""Settings from environment. No secret ever lives in the repo."""
from functools import lru_cache
from typing import Annotated

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.persona import PERSONA


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "development"
    public_base_url: str = ""

    telegram_bot_token: str = ""
    telegram_webhook_secret: str = ""
    project_bot_token: str = ""  # second bot (project companion); empty = feature off
    project_webhook_secret: str = ""
    telegram_allowed_user_ids: Annotated[list[int], NoDecode] = []

    gemini_api_key: str = ""
    groq_api_key: str = ""
    openrouter_api_key: str = ""
    ollama_base_url: str = ""
    github_models_token: str = ""  # a GitHub token with models access; free, rate-limited, no card
    cloudflare_account_id: str = ""  # Workers AI: 10,000 neurons/day free, no card
    cloudflare_api_token: str = ""

    system_prompt: str = PERSONA

    gmail_address: str = ""
    gmail_app_password: str = ""
    stt_model: str = "gemini-3.5-flash"  # concrete id, works on v1 and v1beta
    mem0_llm_model: str = "gemini-3.5-flash-lite"  # concrete id: works on v1 and v1beta
    user_keys_secret: str = ""  # encrypts per-user API keys at rest; falls back to the internal/webhook secret
    internal_api_secret: str = ""  # falls back to telegram_webhook_secret when empty
    telegram_admin_user_id: int = 0  # the owner; always allowed, only one who manages the whitelist. 0 = first allowed id
    admin_api_token: str = ""  # enables /admin/status and /admin/ask; 64 random chars, never in code
    resend_api_key: str = ""
    e2b_api_key: str = ""
    github_token: str = ""  # fine-grained, ONE repo, Contents+Pull requests write: enables Auto-PR for approved forged skills
    github_repo: str = ""  # owner/name, e.g. aliwakkaf103-collab/new-project
    escalation_email: str = "aliwakkaf103@gmail.com"
    email_from: str = "onboarding@resend.dev"
    data_dir: str = "data"
    cf_account_id: str = ""
    cf_api_token: str = ""
    cf_d1_database_id: str = ""
    cf_vectorize_index: str = ""
    google_client_id: str = ""
    google_client_secret: str = ""
    token_enc_key: str = ""  # Fernet key encrypting OAuth tokens at rest; never logged

    # Model names move weekly on free tiers: override by env (comma list = fallback order).
    # Verified live 2026-12-07 with the key: flash-lite-latest and 3.5-flash answer; 2.5-* are retired for new users;
    # pro-latest has no free quota.
    model_gemini_fast: str = "gemini/gemini-4-hydrogen,gemini/gemini-flash-lite-latest,gemini/gemini-3.5-flash"  # hydrogen: free tier (AI Studio docs, 9 كانون الأول 2026)
    model_gemini_deep: str = "gemini/gemini-4-hydrogen,gemini/gemini-3.5-flash,gemini/gemini-flash-latest,gemini/gemini-flash-lite-latest"  # hydrogen first: free, 1M ctx, vision-capable
    model_groq_fast: str = "groq/openai/gpt-oss-20b,groq/qwen/qwen3.8-27b,groq/allam-2-7b"
    model_groq_deep: str = "groq/openai/gpt-oss-120b,groq/qwen/qwen3.8-27b,groq/allam-2-7b"
    model_openrouter: str = "openrouter/openrouter/free"
    # OpenAI-compatible endpoints go through LiteLLM's openai/ prefix with an api_base (ids are env-overridable).
    # GitHub Models are OFF by default: the live probe (9 كانون الأول 2026) showed the endpoint answering plain "OK" (bad_endpoint).
    # To retry later set MODEL_GITHUB_FAST / MODEL_GITHUB_DEEP, e.g. openai/openai/gpt-4.1-mini (needs GITHUB_MODELS_TOKEN).
    model_github_fast: str = ""
    model_github_deep: str = ""
    model_cloudflare_fast: str = "openai/@cf/meta/llama-3.3-70b-instruct-fp8-fast"
    model_cloudflare_deep: str = "openai/@cf/openai/gpt-oss-120b"
    model_ollama: str = "ollama/qwen3:8b"


    @field_validator("telegram_allowed_user_ids", mode="before")
    @classmethod
    def _parse_ids(cls, v):
        """Accepts 123, "123,456", "[123, 456]" or a list."""
        if isinstance(v, int):
            return [v]
        if isinstance(v, str):
            v = v.strip().strip("[]")
            return [int(x) for x in v.replace(" ", "").split(",") if x]
        return v


@lru_cache
def get_settings() -> Settings:
    return Settings()
