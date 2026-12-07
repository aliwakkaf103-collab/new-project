# ADR 0001: LiteLLM + own thin fallback chain, aiogram 3 webhook bot
- LiteLLM (MIT) for provider calls. Own code only for the chain, cooldown, usage counter and cache.
- Gemini free tier: retired 2.5-* models for new users (verified 2026-12-07); default to `gemini-flash-lite-latest` (fast) and `gemini-3.5-flash` (deep). `gemini-pro-latest` has no free quota.
- aiogram 3 (MIT), webhook with secret header, allowlist by Telegram user id (empty allowlist blocks everyone).
- Free-tier content may be used by Google for training: no sensitive data to it (route to local model later, section 2).
