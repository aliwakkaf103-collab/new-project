from __future__ import annotations

import asyncio
import logging
import secrets
from contextlib import asynccontextmanager

from aiogram.types import Update
from fastapi import FastAPI, Header, HTTPException, Request

from app.brain.assistant import Assistant
from app.brain.router import ModelRouter
from app.capabilities import CapabilityStore, Escalator, resend_notifier
from app.config import Settings, get_settings
from app.logging_setup import setup_logging
from app.memory import LongMemory, build_mem0
from app.reminders import Reminders, ReminderStore
from bots.telegram_bot import build_dispatcher, make_bot

log = logging.getLogger("app")


def create_app(settings: Settings | None = None, router: ModelRouter | None = None, bot=None,
               escalator: Escalator | None = None, memory: LongMemory | None = None, reminders: Reminders | None = None) -> FastAPI:
    s = settings or get_settings()
    setup_logging()
    router = router or ModelRouter.from_settings(s)
    notify = resend_notifier(s.resend_api_key, s.escalation_email, s.email_from) if s.resend_api_key else None
    escalator = escalator or Escalator(CapabilityStore(f"{s.data_dir}/app.db"), notify)
    memory = memory or LongMemory(build_mem0(s.gemini_api_key, s.data_dir) if s.gemini_api_key else None)
    reminders = reminders or Reminders(ReminderStore(f"{s.data_dir}/app.db"), router)
    assistant = Assistant(router, s.system_prompt, escalator=escalator, memory=memory, reminders=reminders)
    dp = build_dispatcher(assistant, s.telegram_allowed_user_ids, router.stats)
    if bot is None and s.telegram_bot_token:
        bot = make_bot(s.telegram_bot_token)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        loop_task = None
        if bot is not None:
            async def send(chat_id: int, text: str):
                await bot.send_message(chat_id, text)
            loop_task = asyncio.create_task(reminders.run_forever(send))
        if bot is not None and s.public_base_url:
            await bot.set_webhook(f"{s.public_base_url.rstrip('/')}/telegram/webhook",
                                  secret_token=s.telegram_webhook_secret or None,
                                  drop_pending_updates=False, allowed_updates=["message"])
            log.info("webhook set")
        yield
        if loop_task:
            loop_task.cancel()
        if bot is not None:
            await bot.session.close()

    app = FastAPI(title="new-project", lifespan=lifespan)

    @app.get("/health")
    async def health():
        return {"status": "ok", "env": s.app_env,
                "providers": {k: router.available(k) for k in ("fast", "deep")},
                "telegram": bot is not None}

    @app.post("/telegram/webhook")
    async def webhook(request: Request, x_telegram_bot_api_secret_token: str | None = Header(default=None)):
        if bot is None:
            raise HTTPException(503, "bot not configured")
        if s.telegram_webhook_secret and not secrets.compare_digest(
                x_telegram_bot_api_secret_token or "", s.telegram_webhook_secret):
            raise HTTPException(403, "bad secret")
        update = Update.model_validate(await request.json(), context={"bot": bot})
        await dp.feed_update(bot, update)
        return {"ok": True}

    return app


app = None


def get_app() -> FastAPI:
    global app
    if app is None:
        app = create_app()
    return app
