# new-project: Ali's personal assistant

Private repo. Independent from A30. Plan: `docs/PROJECT_TREE.md`.

## Layout
- `app/` FastAPI server, config, logging, `brain/` (model router, assistant core)
- `bots/` Telegram bot (aiogram 3, webhook, allowlist)
- `skills/`, `web/` placeholders for later sections
- `tests/` pytest. CI runs ruff + pytest before any deploy.

## Run
    uv pip install -r requirements-dev.txt
    cp .env.example .env   # fill locally, never commit
    pytest -q
    uvicorn --factory app.main:get_app

## Router
`app/brain/router.py`: LiteLLM does the provider calls. Chain per task kind (fast/deep/code/vision):
Gemini -> Groq -> OpenRouter :free -> Ollama. 429 or outage puts that model on cooldown and the next answers.
Providers without a key are skipped. Model names are env-overridable (`MODEL_*`), they change weekly.
