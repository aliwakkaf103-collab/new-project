from __future__ import annotations

import asyncio
import logging
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from aiogram.types import BufferedInputFile, Update
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import PlainTextResponse

from app.access import AllowList, ConversationLog, WhitelistSkill
from app.agentloop import AgentLoop
from app.alerts import Alerts, AlertStore
from app.analyst import DataAnalyst, E2BRunner
from app.autopr import AutoPR
from app.botname import BotNameSkill
from app.brain.assistant import Assistant
from app.brain.research import Researcher
from app.brain.router import ModelRouter
from app.brief import Brief, BriefStore
from app.capabilities import READY_REPLY, CapabilityStore, Escalator, resend_notifier
from app.cfstore import D1Log
from app.cfstore import from_env as cf_from_env
from app.config import Settings, get_settings
from app.connections import ConnectionsSkill, ServiceEntry
from app.conversation import PrefSkill, PrefStore
from app.decision import DecisionSim
from app.desktop import DesktopSkill, DeviceStore
from app.desktop import register_routes as register_desktop_routes
from app.devagent import DevAgent
from app.digest import FWD_PREFIX, Digest
from app.docmaker import DocMaker
from app.docs import DocReader, gemini_native
from app.expiry import Expiry, ExpiryStore
from app.extras import Actionable, CouncilSkill, NotesSkill, NotesStore, SkillsSkill, SkillStore
from app.feeds import FeedLoop, FeedsSkill, FeedStore
from app.focus import Focus, FocusStore
from app.forge import E2BSandbox, Forge, ForgeStore
from app.gcal import CalendarSkill, GoogleCalendar, TokenStore
from app.gdrive import DriveSkill, GoogleDrive
from app.gmail import GmailSkill, GoogleMail
from app.hooks import Hooks, HookStore, build_hooks_router
from app.imagelab import ImageLab
from app.images import Images
from app.intent import IntentRouter
from app.ledger import Ledger, LedgerStore
from app.libadd import LibAdder
from app.libwatch import LibWatch, LibWatchLoop, LibWatchSkill
from app.logging_setup import setup_logging
from app.longwrite import LongWriter
from app.mathlab import MathLabSkill
from app.medialab import MediaLab
from app.memory import LongMemory, build_mem0
from app.memory_cmds import MemoryCommands
from app.memory_quality import make_summarizer
from app.operator import ErrorHandler, ErrorStore, Operator
from app.ops import Health
from app.profiles import Profiles
from app.projectbot import ProjectCompanion, ProjectQuestionRedirect, ProjectStore
from app.reminders import Reminders, ReminderStore
from app.repair import Repairer, RepoSandbox
from app.securityscan import SecurityScanSkill
from app.tasker import TaskerSkill, TaskerStore
from app.tasker import register_routes as register_tasker_routes
from app.team import Team
from app.teamnote import TeamNote
from app.textlab import TextLab
from app.toolreg import build_tools
from app.tools.gold import GoldSkill
from app.tools.mail import EnvMailCredentials, MailSkill
from app.tools.search import SearchSkill
from app.userkeys import KeyFlow, UserKeyStore
from app.vault import VaultSkill, VaultStore, register_vault_routes
from app.voice import Voice
from app.web import WebAuth, WebStore, build_web_router
from app.webagent import WebAgentSkill
from bots.telegram_bot import build_dispatcher, build_project_dispatcher, make_bot

log = logging.getLogger("app")

APP_VERSION = "4.54"  # single source of truth: web router, admin router, and the architecture diagram


def create_app(settings: Settings | None = None, router: ModelRouter | None = None, bot=None,
               escalator: Escalator | None = None, memory: LongMemory | None = None, reminders: Reminders | None = None) -> FastAPI:
    s = settings or get_settings()
    setup_logging()
    router = router or ModelRouter.from_settings(s)
    notify = resend_notifier(s.resend_api_key, s.escalation_email, s.email_from) if s.resend_api_key else None
    escalator = escalator or Escalator(CapabilityStore(f"{s.data_dir}/app.db"), notify)
    admin_chat = s.telegram_admin_user_id or (s.telegram_allowed_user_ids[0] if s.telegram_allowed_user_ids else 0)
    # one memory space per Telegram chat; the owner's older "ali" space stays his, so nothing is lost
    memory = memory or LongMemory(build_mem0(s.gemini_api_key, s.data_dir, s.mem0_llm_model) if s.gemini_api_key else None,
                                  legacy={admin_chat: "ali"} if admin_chat else None)
    reminders = reminders or Reminders(ReminderStore(f"{s.data_dir}/app.db"), router)
    gold = GoldSkill()
    alerts = Alerts(AlertStore(f"{s.data_dir}/app.db"), router, report_fn=lambda: gold.try_handle(0, "سعر الذهب"))
    searcher = SearchSkill(router)
    skills = [gold, searcher]
    mail = None
    if s.gmail_address and s.gmail_app_password:
        mail = MailSkill(router, EnvMailCredentials(s.gmail_address, s.gmail_app_password, s.telegram_allowed_user_ids))
        skills.insert(0, mail)
    expiry = Expiry(ExpiryStore(f"{s.data_dir}/app.db"), router, gemini_native, s.gemini_api_key, s.stt_model)
    from app.prayer import Prayer
    from app.rainwatch import RainWatch, RainWatchStore
    from app.weather import Weather
    rainwatch = RainWatch(RainWatchStore(f"{s.data_dir}/app.db"))
    brief = Brief(BriefStore(f"{s.data_dir}/app.db"), gold, mail, reminders.store, alerts.store, weather=Weather(), prayer=Prayer())
    health = Health(router, s.data_dir, list(s.telegram_allowed_user_ids))
    ksecret = s.user_keys_secret or s.internal_api_secret or s.telegram_webhook_secret
    keyflow = KeyFlow(UserKeyStore(f"{s.data_dir}/app.db", ksecret) if ksecret else None)
    admins = [s.telegram_admin_user_id] if s.telegram_admin_user_id else list(s.telegram_allowed_user_ids[:1])
    focus = Focus(FocusStore(f"{s.data_dir}/app.db"), router)
    from app.quiet import QuietHours, QuietStore
    quiet = QuietHours(QuietStore(f"{s.data_dir}/app.db"))
    docmaker = DocMaker(router)
    desktop_store = DeviceStore(f"{s.data_dir}/desktop.db")
    desktop = DesktopSkill(desktop_store)
    tasker_store = TaskerStore(f"{s.data_dir}/tasker.db")
    tasker = TaskerSkill(tasker_store)
    feed_store = FeedStore(f"{s.data_dir}/feeds.db")
    feeds = FeedsSkill(feed_store)
    textlab = TextLab()
    from app.regen import RegenSkill
    regen = RegenSkill()  # N7: «هات غيرو» regenerates the previous output
    mathlab = MathLabSkill()
    devagent = DevAgent(router, s.e2b_api_key)
    longwriter = LongWriter(router)
    ledger = Ledger(LedgerStore(f"{s.data_dir}/app.db"), router, f"{s.data_dir}/exports")
    notes_store = NotesStore(f"{s.data_dir}/app.db")
    from app.activity import ActivityLog
    activity = ActivityLog(f"{s.data_dir}/app.db")
    allow = AllowList(f"{s.data_dir}/app.db", s.telegram_allowed_user_ids, admins, activity=activity)
    from app.killswitch import KillSwitch
    killswitch = KillSwitch(f"{s.data_dir}/app.db", activity=activity)
    from app.quota import Quota
    quota = Quota(f"{s.data_dir}/app.db")
    profiles = Profiles(f"{s.data_dir}/app.db", allow.admins)
    webagent = WebAgentSkill(router, s.e2b_api_key, profiles.is_owner)
    secscan = SecurityScanSkill(profiles.is_owner, root=Path(__file__).parent.parent)
    libwatch = LibWatchSkill(profiles.is_owner, LibWatch(Path(__file__).parent.parent / "requirements.txt"))
    gcal_skill = None
    gcal = None
    vault_store = None
    if s.token_enc_key:
        from cryptography.fernet import Fernet
        vault_store = VaultStore(f"{s.data_dir}/app.db", Fernet(s.token_enc_key.encode()))
    if s.google_client_id and s.google_client_secret and s.token_enc_key:
        gcal_store = TokenStore(f"{s.data_dir}/app.db", Fernet(s.token_enc_key.encode()))
        gcal = GoogleCalendar(gcal_store, s.google_client_id, s.google_client_secret,
                              f"{s.public_base_url.rstrip('/')}/oauth/google/callback" if s.public_base_url else "")
    gmail_service = None
    drive_service = None
    if gcal is not None:
        gmail_service = GoogleMail(gcal_store, s.google_client_id, s.google_client_secret, gcal.redirect,
                                   blocklist_path=f"{s.data_dir}/link_blocklist.txt")
        drive_service = GoogleDrive(gcal_store, s.google_client_id, s.google_client_secret, gcal.redirect)
    gcal_skill = CalendarSkill(gcal)
    brief.calendar = gcal  # lane 2: calendar section for linked users (None until Google OAuth env is set)
    gmail_skill = GmailSkill(gmail_service, is_owner=profiles.is_owner)
    from app.mailrules import MailRules, MailRuleStore
    mail_rules = MailRules(MailRuleStore(f"{s.data_dir}/mailrules.db"),
                           fetcher=(gmail_service.recent if gmail_service is not None else None))
    drive_skill = DriveSkill(drive_service)
    vault_skill = VaultSkill(vault_store, profiles.is_owner, s.public_base_url)
    from app.calm import CalmSkill
    from app.connect import ConnectSkill
    connect = ConnectSkill(gcal_skill, gmail_skill, drive_skill)  # N2/N3: deterministic «اربط X» routing
    connections = ConnectionsSkill(gcal_store if gcal is not None else None, [
        ServiceEntry("calendar", ("التقويم", "كالندر"), "تقويم Google", gcal),
        ServiceEntry("gmail", ("الإيميل", "الايميل", "جيميل", "بريدي"), "Gmail", gmail_service),
        ServiceEntry("drive", ("درايف", "جوجل درايف"), "Google Drive", drive_service)])
    convlog = ConversationLog(f"{s.data_dir}/app.db")
    convlog, vecmem = cf_from_env({"CF_ACCOUNT_ID": s.cf_account_id, "CF_API_TOKEN": s.cf_api_token,
                                   "CF_D1_DATABASE_ID": s.cf_d1_database_id, "CF_VECTORIZE_INDEX": s.cf_vectorize_index},
                                  convlog, s.gemini_api_key)
    memory.attach_log(convlog)
    memory.attach_vector(vecmem)
    prefs = PrefStore(f"{s.data_dir}/prefs.json")
    for _adm in admins:  # Ali's standing order: the owner gets text by default, voice only if he asks (live test 2:25)
        prefs.ensure_default(_adm, voice="never")
    researcher = Researcher(router, searcher)
    actionable = Actionable(router, reminders.store)
    hooks = Hooks(HookStore(f"{s.data_dir}/app.db"), router, reminders, notes_store, lambda cid: cid in allow.ids, s.public_base_url)
    from app.approvals import Approvals, whitelist_executor
    from app.migrate import durable_connect as _dc
    approvals_db = _dc(f"{s.data_dir}/app.db")
    approvals = Approvals(approvals_db, {"whitelist": whitelist_executor(allow)}, activity=activity)
    whitelist = WhitelistSkill(allow, approvals)
    tools = build_tools(profiles, reminders, alerts, focus, notes_store, gold, researcher, router, whitelist)
    sandbox = E2BSandbox(s.e2b_api_key) if s.e2b_api_key else None
    forge = Forge(ForgeStore(f"{s.data_dir}/app.db"), router, tools, sandbox, profiles.is_owner)
    forge.load()
    forge.load_repo(Path(__file__).parent / "forged")  # skills merged through Auto-PR (sha256-checked)
    if s.github_token and s.github_repo:
        forge.autopr = AutoPR(s.github_token, s.github_repo)
    team = Team(router, searcher)
    from app.deepresearch import DeepResearch
    deep_research = DeepResearch(router, searcher)
    from app.ghub import GHubSkill, GitHubReader
    from app.linkcheck import LinkCheckSkill
    ghub = GHubSkill(GitHubReader(s.github_repo, s.github_token) if s.github_repo else None)
    from app.convert import ConvertSkill
    from app.hijri import HijriSkill
    from app.longtask import LongTaskRunner
    from app.occasions import OccasionsSkill
    from app.prayer import PrayerSkill
    from app.qibla import QiblaSkill
    from app.quran import QuranSkill
    from app.rates import RatesSkill
    from app.sun import SunSkill
    from app.weather import WeatherSkill
    from app.wiki import WikiSkill
    longtask = LongTaskRunner(team, f"{s.data_dir}/longtasks.db")
    longtask.resume()  # 6.1.2: tasks from before a redeploy are marked interrupted, never silently lost
    teamnote = TeamNote(escalator)
    from app.activity import ActivitySkill
    activity_skill = ActivitySkill(activity, convlog, profiles.is_owner)
    from app.docs import CompareDocs
    docs_reader = DocReader(router, s.gemini_api_key, s.stt_model,
                            analyst=DataAnalyst(router, E2BRunner(s.e2b_api_key)) if s.e2b_api_key else None)
    from app.apkanswer import ApkAnswerSkill
    from app.invites import InviteFlow, InviteSkill, InviteStore
    from app.latency import Latency
    from app.smalltalk import SmalltalkSkill
    from app.whatsnew import WhatsNewSkill
    invite_store = InviteStore(f"{s.data_dir}/app.db")
    assistant = Assistant(router, s.system_prompt, escalator=escalator, memory=memory, reminders=reminders, skills=skills, prefs=prefs, keys=keyflow, researcher=researcher, profiles=profiles, tools=tools, pre_skills=[activity_skill, WhatsNewSkill(profiles.is_owner), quiet, InviteSkill(invite_store, profiles.is_owner), whitelist, ApkAnswerSkill(docmaker), SmalltalkSkill(), CalmSkill(), ProjectQuestionRedirect(), forge, teamnote, team, longtask, ghub, LinkCheckSkill(), WeatherSkill(), PrayerSkill(), SunSkill(), HijriSkill(), OccasionsSkill(), QiblaSkill(), QuranSkill(), WikiSkill(), RatesSkill(), ConvertSkill(), rainwatch, deep_research, docmaker, longwriter, BotNameSkill(profiles, router), focus, ledger, actionable, NotesSkill(notes_store), SkillsSkill(SkillStore(f"{s.data_dir}/app.db"), router), CouncilSkill(router, researcher), DecisionSim(router), devagent, desktop, regen, tasker, feeds, MemoryCommands(memory, summarize=make_summarizer(router, profiles)), PrefSkill(prefs), health, mail_rules, CompareDocs(docs_reader), alerts, brief, expiry, textlab, mathlab, webagent, secscan, libwatch, connect, gcal_skill, gmail_skill, drive_skill, connections, vault_skill, IntentRouter(router, forge, team, teamnote, profiles.is_owner, longtask=longtask)])
    assistant.convlog = convlog
    from app.pinstore import PinStore
    assistant.pins = PinStore(f"{s.data_dir}/model_pins.json", convlog if isinstance(convlog, D1Log) else None)
    assistant.pins.load_into(assistant.pinned)  # the owner's /model pick survives restarts (and redeploys with Cloudflare memory)
    assistant.audit = activity  # 6.3.3
    activity.prune(90)
    longwriter.history = lambda cid: [m for m in assistant._hist[cid] if not m["content"].startswith(FWD_PREFIX)]
    assistant.suggester = textlab
    assistant.agent_loop = AgentLoop(tools, router)
    textlab.set_rerun(lambda cid, t_: assistant.reply(cid, t_))
    regen.set_rerun(lambda cid, t_: assistant.reply(cid, t_))
    regen.history = lambda cid: [m["content"] for m in assistant._hist[cid] if m["role"] == "user" and not m["content"].startswith(FWD_PREFIX)]
    for _sk in assistant.pre_skills:
        if isinstance(_sk, IntentRouter):  # F3: the classifier sees the user's last messages (never forwarded content) to resolve "ابنيها"
            _sk.history = lambda cid: [m["content"] for m in assistant._hist[cid] if m["role"] == "user" and not m["content"].startswith(FWD_PREFIX)]
    voice_engine = Voice(s.data_dir, s.gemini_api_key, s.stt_model, groq_api_key=s.groq_api_key)
    web_store = WebStore(f"{s.data_dir}/app.db")
    webauth = WebAuth(web_store, s.public_base_url)
    from app.updateguard import UpdateGuard
    update_guard = UpdateGuard(f"{s.data_dir}/app.db")
    from app.reactions import ReactionStore
    reaction_store = ReactionStore(f"{s.data_dir}/app.db")
    from bots.telegram_bot import build_invite_router
    latency = Latency()
    dp = build_dispatcher(assistant, allow, router.stats,
                          voice_engine,
                          docs_reader, expiry, Images(router), keyflow, actionable, profiles, Digest(router, profiles), ledger, hooks, webauth, docmaker=docmaker, devagent=devagent, lab=ImageLab(), medialab=MediaLab(), webagent=webagent, vault=vault_store, reactions=reaction_store, approvals=approvals, killswitch=killswitch, quota=quota, latency=latency)
    dp.include_router(build_invite_router(InviteFlow(invite_store, allow)))  # latency wired into the text handler via build_dispatcher  # strangers: only a valid invite code gets an answer
    if bot is None and s.telegram_bot_token:
        bot = make_bot(s.telegram_bot_token)
    pbot = pdp = operator = companion = None

    async def self_health() -> bool:
        if not s.public_base_url:
            return True
        import httpx
        async with httpx.AsyncClient(timeout=10) as c:
            return (await c.get(s.public_base_url.rstrip("/") + "/health")).status_code == 200
    if s.project_bot_token:  # strictly off when unset
        pbot = make_bot(s.project_bot_token)
        owners = {s.telegram_admin_user_id} if s.telegram_admin_user_id else set(allow.admins)
        companion = ProjectCompanion(router, ProjectStore(f"{s.data_dir}/app.db"), owners, requests=escalator.store)
        pdp = build_project_dispatcher(companion)
        if owners:
            err_store = ErrorStore(f"{s.data_dir}/app.db")
            logging.getLogger().addHandler(ErrorHandler(err_store))
            repairer = Repairer(router, forge.autopr, RepoSandbox(s.e2b_api_key)) if (forge.autopr and s.e2b_api_key) else None
            operator = Operator(router, err_store, Path(__file__).parent.parent, next(iter(owners)), repairer=repairer, pr=forge.autopr, health=self_health,
                            libadd=LibAdder(forge.autopr, s.e2b_api_key) if (forge.autopr and s.e2b_api_key) else None)
            companion.operator = operator
            def _version():
                import json as _json
                return _json.loads((Path(__file__).parent / "assets" / "project" / "progress.json").read_text(encoding="utf-8")).get("version", "?")
            def _ago(ts):
                import time as _time
                if not ts:
                    return "لسا"
                m = int((_time.time() - ts) // 60)
                return f"قبل {m} دقيقة" if m < 120 else f"قبل {m // 60} ساعة"
            def _mem_mode():
                if not isinstance(convlog, D1Log):
                    return "محلية مؤقتة (تصفَر بإعادة النشر)"
                d1 = f"D1: {convlog.writes_ok} كتابة ناجحة و{convlog.writes_fail} فاشلة، آخر كتابة {_ago(convlog.last_write_ts)}"
                vm = f"Vectorize: {vecmem.upserts_ok} تضمين ناجح و{vecmem.upserts_fail} فاشل، آخر تضمين {_ago(vecmem.last_upsert_ts)}" if vecmem is not None else "Vectorize: غير مفعّل"
                return f"دائمة (Cloudflare). {d1}. {vm}"
            def _turns_today():
                import time as _time
                return str(convlog.count_since(_time.time() - 86400)) + " محادثة بآخر ٢٤ ساعة"
            operator.set_live({"الإصدار": _version, "الذاكرة": _mem_mode, "النشاط": _turns_today,
                               "المستخدمون المسموحون": lambda: str(len(allow.ids))})

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        op_task = None
        if isinstance(convlog, D1Log):
            try:
                await convlog.init()
                restored = await convlog.refresh()
                logging.getLogger("main").info("cloudflare memory active: %d turns restored", restored)
                logging.getLogger("main").info("model picks restored: %d", await assistant.pins.restore_from_d1(assistant.pinned))
            except Exception as e:
                logging.getLogger("main").error("cloudflare memory init failed, local mirror still works: %s", type(e).__name__)
        probe_task = asyncio.create_task(router.probe_models()) if hasattr(router, "probe_models") else None  # lesson: probe at startup, never trust a model id
        loop_task = alert_task = brief_task = rain_task = expiry_task = health_task = focus_task = feeds_task = libwatch_task = mailrules_task = quiet_task = None
        if bot is not None:
            async def _raw_send(chat_id: int, text: str):
                await bot.send_message(chat_id, text)
            from app.sendq import SendQueue
            send = SendQueue(_raw_send)  # 14.3.3: proactive bursts queue FIFO and respect flood retry_after
            team.send = send
            longtask.send = send
            asyncio.create_task(longtask.drain_notifications())  # deliver completions that missed their notification
            async def voice_send(chat_id: int, text: str):
                ogg = await voice_engine.synthesize(text)
                if ogg:
                    await bot.send_voice(chat_id, BufferedInputFile(ogg, filename="alert.ogg"))
            loop_task = asyncio.create_task(reminders.run_forever(focus.gate(send, "reminders")))
            alert_task = asyncio.create_task(alerts.run_forever(quiet.gate(focus.gate(send, "alerts"), "alerts"), voice_send=voice_send))
            brief_task = asyncio.create_task(brief.run_forever(quiet.gate(focus.gate(send, "brief"), "brief")))
            rain_task = asyncio.create_task(rainwatch.run_forever(quiet.gate(focus.gate(send, "brief"), "brief")))
            expiry_task = asyncio.create_task(expiry.run_forever(quiet.gate(focus.gate(send, "expiry"), "expiry")))
            focus_task = asyncio.create_task(focus.run_forever(send))
            quiet_task = asyncio.create_task(quiet.run_forever(send))
            health_task = asyncio.create_task(health.run_forever(send))
            feeds_task = asyncio.create_task(FeedLoop(feed_store).run_forever(quiet.gate(focus.gate(send, "brief"), "brief")))
            libwatch_task = asyncio.create_task(LibWatchLoop(LibWatch(Path(__file__).parent.parent / "requirements.txt"), f"{s.data_dir}/libwatch.txt", owner_id=s.telegram_admin_user_id or (next(iter(allow.admins)) if allow.admins else None)).run_forever(focus.gate(send, "brief")))
            mailrules_task = asyncio.create_task(mail_rules.run_forever(quiet.gate(focus.gate(send, "alerts"), "alerts")))
        if bot is not None and s.public_base_url:
            await bot.set_webhook(f"{s.public_base_url.rstrip('/')}/telegram/webhook",
                                  secret_token=s.telegram_webhook_secret or None,
                                  drop_pending_updates=False, allowed_updates=["message", "message_reaction", "callback_query"])
            log.info("webhook set")
        if pbot is not None and s.public_base_url:
            await pbot.set_webhook(f"{s.public_base_url.rstrip('/')}/telegram/project-webhook",
                                   secret_token=s.project_webhook_secret or None,
                                   drop_pending_updates=False, allowed_updates=["message", "message_reaction"])
            # project bot: no callback_query — approvals live on the main bot only; the companion never sends buttons
            log.info("project webhook set")
        if pbot is not None and operator is not None:
            async def psend(chat_id: int, text: str):
                await pbot.send_message(chat_id, text)
            op_task = asyncio.create_task(operator.run_forever(psend))
        yield
        if probe_task:
            probe_task.cancel()
        if op_task:
            op_task.cancel()
        if pbot is not None:
            await pbot.session.close()
        if loop_task:
            loop_task.cancel()
        if alert_task:
            alert_task.cancel()
        if mailrules_task:
            mailrules_task.cancel()
        if brief_task:
            brief_task.cancel()
        if rain_task:
            rain_task.cancel()
        if expiry_task:
            expiry_task.cancel()
        if health_task:
            health_task.cancel()
        if focus_task:
            focus_task.cancel()
        if feeds_task:
            feeds_task.cancel()
        if libwatch_task:
            libwatch_task.cancel()
        if quiet_task:
            quiet_task.cancel()
        if bot is not None:
            await bot.session.close()

    app = FastAPI(title="new-project", lifespan=lifespan)

    register_desktop_routes(app, desktop_store)
    register_tasker_routes(app, tasker_store)
    register_vault_routes(app, vault_store)

    @app.get("/oauth/google/callback")
    async def google_oauth_callback(code: str = "", state: str = ""):
        if gcal is None:
            return PlainTextResponse("ربط الحسابات لسا ما انفعّل.", status_code=503)
        service = {"gmail": gmail_service, "drive": drive_service}.get(state.split(".", 1)[0], gcal)
        return PlainTextResponse(await service.handle_callback(code, state))

    @app.get("/health")
    async def health_endpoint():
        return {"status": "ok", "env": s.app_env,
                "providers": {k: router.available(k) for k in ("fast", "deep")},
                "telegram": bot is not None}

    @app.post("/telegram/webhook")
    async def webhook(request: Request, x_telegram_bot_api_secret_token: str | None = Header(default=None)):
        if bot is None:
            raise HTTPException(503, "bot not configured")
        # Fail closed in production: no secret configured means the endpoint stays dark rather than open.
        if not s.telegram_webhook_secret:
            if s.app_env == "production":
                raise HTTPException(503, "webhook secret not configured")
        elif not secrets.compare_digest(x_telegram_bot_api_secret_token or "", s.telegram_webhook_secret):
            raise HTTPException(403, "bad secret")
        update = Update.model_validate(await request.json(), context={"bot": bot})
        if update_guard.is_dup("main", update.update_id):
            return {"ok": True}  # Telegram retry: processed already, ack without re-running
        await dp.feed_update(bot, update)
        return {"ok": True}

    @app.post("/telegram/project-webhook")
    async def project_webhook(request: Request, x_telegram_bot_api_secret_token: str | None = Header(default=None)):
        if pbot is None:
            raise HTTPException(503, "project bot not configured")
        if not s.project_webhook_secret:
            if s.app_env == "production":
                raise HTTPException(503, "webhook secret not configured")
        elif not secrets.compare_digest(x_telegram_bot_api_secret_token or "", s.project_webhook_secret):
            raise HTTPException(403, "bad secret")
        update = Update.model_validate(await request.json(), context={"bot": pbot})
        if update_guard.is_dup("project", update.update_id):
            return {"ok": True}
        await pdp.feed_update(pbot, update)
        return {"ok": True}

    internal_secret = s.internal_api_secret or s.telegram_webhook_secret

    def check_internal(secret: str | None) -> None:
        if not internal_secret:
            raise HTTPException(503, "internal api disabled")
        if not secrets.compare_digest(secret or "", internal_secret):
            raise HTTPException(403, "bad secret")

    store = escalator.store

    @app.get("/internal/capability-requests")
    async def list_requests(status: str = "open", x_internal_secret: str | None = Header(default=None)):
        """Polled by the lead. status: open (default), acked, done, all."""
        check_internal(x_internal_secret)
        if status not in ("open", "acked", "done", "all"):
            raise HTTPException(400, "bad status")
        return {"requests": store.list(status)}

    @app.post("/internal/capability-requests/{rid}/ack")
    async def ack_request(rid: str, x_internal_secret: str | None = Header(default=None)):
        check_internal(x_internal_secret)
        if not store.set_status(rid, "acked"):
            raise HTTPException(404, "unknown id")
        return {"id": rid, "status": "acked"}

    @app.post("/internal/capability-requests/{rid}/done")
    async def done_request(rid: str, x_internal_secret: str | None = Header(default=None)):
        """Capability landed: close it and tell Ali to try his original request."""
        check_internal(x_internal_secret)
        info = store.close(rid)
        if not info:
            raise HTTPException(404, "unknown id")
        if bot is not None:
            await bot.send_message(info["chat_id"], profiles.localize(info["chat_id"], READY_REPLY.format(request=info["message"])))
            for cid, msg in store.waiters(rid):  # everyone who asked for the same thing meanwhile hears too
                if cid != info["chat_id"]:
                    await bot.send_message(cid, profiles.localize(cid, READY_REPLY.format(request=msg)))
        return {"id": rid, "status": "done"}

    if bot is not None and webauth is not None:
        async def send_code(chat_id: int, code: str):
            await bot.send_message(chat_id, f"رمز دخول المتصفح: {code}\nصالح 5 دقائق. إذا مو أنت اللي طلبته تجاهله.")
        app.include_router(build_web_router(assistant, allow.ids, web_store, send_code, profiles, keyflow.is_secret, s.public_base_url, prefs=prefs, allowlist=allow, version=APP_VERSION))
    from app.admin_api import build_admin_router
    app.include_router(build_hooks_router(hooks))
    app.include_router(build_admin_router(s.admin_api_token, assistant, health, router, escalator, version=APP_VERSION, convlog=convlog, allowlist=allow, profiles=profiles,
                                          companion=companion, operator=operator, memory=memory, reminders_store=reminders.store, prefs=prefs, latency=latency))

    return app


app = None


def get_app() -> FastAPI:
    global app
    if app is None:
        app = create_app()
    return app
