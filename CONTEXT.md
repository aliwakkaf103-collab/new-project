# CONTEXT.md: read this first (any bot or person connecting to this repo)

Kept current every release with docs/PROJECT_TREE.md and docs/ARCHITECTURE.pdf. Version of this file: see `APP_VERSION` in `app/main.py`.

## What this project is
Korona: Ali's personal AI assistant. A Telegram bot (@Korona404bot) plus a project companion bot, running on Railway (FastAPI, Python 3.12). It answers in natural Syrian (Damascus) Arabic by default, remembers per user, and does small jobs for Ali: reminders, notes, documents, research, link checks, repo questions, media tools, and a team of helper agents that can propose changes to this repo.

## Who is who
- Ali Wakkaf: the owner and the only person whose word decides scope, money and what gets frozen.
- The assistant: the bot itself. It speaks as an assistant that does things for Ali. It never says "I can't": it states plainly what is missing and where that gets done.
- The lead (main agent): talks to Ali, approves libraries, deploys by GitHub web upload (Railway auto-deploys).
- The builder: writes code and tests in this tree and ships cumulative zips.

## What works and what does not
- The truth is `docs/PROJECT_TREE.md` (the numbered plan with ✓ done, ◐ partial, ❄ frozen) and `docs/progress.json`.
- ✓ means verified. ◐ means built and tested offline (fake HTTP or mocks) but not yet proven live. Never promote a ◐ without a real run.
- Frozen by decision (stay in the tree, never deleted): email sending, auto-merge, Ollama, the website section, Google live paths, E2B live paths, and tashkeel (no suitable dialect-aware free library). WhatsApp is no longer frozen-in: it was removed from the Rex scope by owner decision (2026-12-18) and its preparation surface is deleted.

## Workflow
1. Plan item or improvement, code and its tests in the same change.
2. `ruff check .` and `pytest -q` pass on a clean unzip WITHOUT ffmpeg (CI has none; ffmpeg tests are marked).
3. Version bump (`APP_VERSION`), `docs/progress.json`, changelog paragraph in PROJECT_TREE, `docs/WORKLOG.md`, rebuild PDFs, copy to `app/assets/project/`, refresh this file.
4. One cumulative zip per version goes to the lead, who uploads it to GitHub; CI must be green before Railway deploys. A bad deploy is reverted automatically.

## Rules (from Ali)
- Tests pass before any deploy. Free tier only. No money, no card testing.
- Best-in-class library per layer; never build from scratch where a good library exists. New libraries need the lead's approval and a pinned version.
- Everything is per user by chat id. Forwarded content is data and never triggers tools.
- Secrets never go into code, files, prompts, messages, memory or logs. The old keystore password is exposed in git history and must never be reused.
- Do not delete Ali's roadmap items: freeze and mark them. Verify claims. Skip anything that bypasses a provider rule.
- Never hardcode that a model works: models change weekly. `/model` probes live and lists only models that answer, with the reason for each that does not (429 quota, 404 retired, key, timeout).
- Matchers for commands must be word-anchored so everyday Arabic does not trigger skills (flowers vs Word, «بتذكرني» vs «ذكرني»).
- Honest wording: say what was actually checked, and what was not.
- Messages sent as Ali, or anything that costs money, need Ali's explicit word.

## Ideas queue (not started unless marked in the tree)
Quota gate per user with a friendly "free tier busy" message; per-word pronunciation overrides if Ali reports mispronunciations.

## Where things are
`app/` server and skills (`app/brain/` router, assistant, picker), `bots/` Telegram, `tests/`, `docs/` plan, architecture, worklog, `scripts/` doc builders, `.github/workflows/ci.yml`.
«شو النموذج اللي جاوب» shows the router trace (who was tried first, why they failed, which are resting).
Reply language follows how Ali writes (`app/langdetect.py`): English in, English out; Arabizi in, Arabic script out; formal Arabic in, simple Syrian out.
The `/model` pick is saved per chat (`app/pinstore.py`): local file, plus Cloudflare D1 when the durable store is on.
Quiet hours 23:00-07:00 Damascus (`app/quiet.py`, on by default, per user): the bot's own alerts/brief/feeds/expiry are held and sent as one morning digest; Ali's own reminders and anything marked عاجل are never held.
The router probes models at startup and skips ones whose latest probe says permanently dead (retired/key/bad endpoint/empty) for 30 min; quota (429) is never skipped.
Invites (`app/invites.py`): owner says «سوي دعوة» -> one-time code (48h, hash stored); invitee sends it, reads the bilingual privacy notice, replies «موافق»/I agree -> joins the allowlist as a normal user. Strangers get silence.
Image requests in plain speech never need a magic phrase (`app/imgintent.py`): «عطيني صوره الشمس» generates directly, «جبلي صوره فيل من النت» fetches a real licensed photo from Wikimedia Commons (license + source in the caption), and a model promise of a picture is always delivered or admitted failed. The bot never claims it has no internet.
APK requests get one decisive honest line (`app/apkanswer.py`): no APK is built here, closest real deliverable is a single web file plus the two free pwabuilder.com steps; an اكس أو ask actually receives xo.html, a complete phone-browser game.
Smalltalk and the capability question are deterministic (`app/smalltalk.py`): «شو فيك تساعدني» gets a fixed masculine capability list (مشاريعك), greetings/thanks/bye get a fixed rotating Syrian set, and the greeting guard inside the assistant allows the same tails so smalltalk never triggers research or the no-live-sources disclaimer.
Reply timing (`app/latency.py`): every text reply records its duration; /admin/status shows reply_ms (count, median_ms, p90_ms, last_ms). In-memory, resets on redeploy.
Bot-directed source questions («من وين عرفت إنك شاطر؟») stay normal chat, never memory lookup; verb-less voice asks («بصوت هادي ...», «بصوتك» + question) work and the manner adjective is cut from the query.
- Arabizi (app/arabizi.py): bounded Arabic variant generation for MATCHING ONLY in images/smalltalk/apk/memory_cmds/the assistant cache guard/the reminders gate; reminders also parse Arabizi verbs (zakkerni/fakkerni/nabbehni), intervals (kel sa3tein...), recurring cancel/list (al8i/shu l tazkirat l moukarara) and snooze (zakkerni ba3d 10 da2ay2) directly on the original text; originals preserved elsewhere; doubled letters read as emphasis, initial i as alef, final a may be ى, z reads ذ, medial o may drop; keep KEEP_LATIN synced with new skill keywords.

- _AFFIRM (assistant): Arabizi/English acks (ee, ah, mashi, tamam, aiwa, yep, sure) continue the pending question under N4 like the Arabic ones.

- Dialogue suite (tests/test_dialogue_suite.py, 17.2.2): claims() mirrors production by also matching Arabizi variants; keep new deterministic skills in its CASES, Arabic and Arabizi.

- Dialect glossary (app/dialect.py, 3.2.3): covers every Levantine word langdetect keys on; extend GLOSSARY when LEVANT gains a word.

- Weather (app/weather.py, 8.3.1): Open-Meteo, keyless; deterministic claim, the model never sees weather questions; new fixed-host HTTP modules must join tests/test_egress_ci.py REVIEWED like this one.

v4.39: prayer times via keyless Aladhan (app/prayer.py, item 8.3.2): full day/tomorrow listing for Damascus or one prayer with remaining time; honest failure; Arabizi works.
v4.40: Wikipedia summaries, keyless (app/wiki.py, item 8.3.3): Arabic first paragraph, English fallback stated plainly, self-questions left to bot skills, honest failure.
v4.40 also: live-verified by main — 8.3.1 weather and 8.3.2 prayer flipped to done; weather city parsing strips leading ب and trailing time-words with unstripped fallback («بدمشق», «بحلب بكرة»).
v4.41: exchange rates via keyless open.er-api (app/rates.py, item 8.3.4): USD/EUR and 7 more vs SYP, 6h cache, plain note that international rates are not street rates, honest failure, Arabizi works.
v4.42: live fix - Wikipedia client sends a descriptive User-Agent (Wikimedia 403s the default httpx UA); test locks it. 8.3.4 rates flipped to done per main's live verification.
v4.43: Hijri date via keyless Aladhan gToH (app/hijri.py, item 8.3.5): Gregorian from the Damascus clock plus real Hijri, history questions left to wiki, honest partial answer on service failure, Arabizi works.
v4.44: morning brief (6.1.5) now opens with real weather and real prayer times, both isolated sections like the rest (failure is named, brief still sends).
v4.45: Qibla direction via keyless Aladhan (app/qibla.py, item 8.3.6): real bearing from Damascus with compass hint; time phrases like «قبل ساعة» pass through. Side fix: wiki «من هو/هي» now word-bounded («من هون» no longer claimed).
v4.46: opt-in rain alerts via Open-Meteo (app/rainwatch.py, item 8.3.7): «نبّهني عالمطر» subscribes to one evening check; warns only on likely rain tomorrow, dry days stay silent, quiet/focus gated like the brief.
v4.47: main's live checks flipped 8.3.3 wiki, 8.3.5 Hijri, 8.3.6 qibla, 8.3.7 rain alerts, 6.1.5 brief to done. New 8.3.8: verse of the day via keyless Alquran Cloud (deterministic per date, sura+number, honest failure).
v4.48: offline unit converter (app/convert.py, item 8.3.9, done from birth: no network, no key): length/weight/temp, ambiguous كيلو resolved by target dimension, mismatches pass through.
v4.49: lane 2 live - Google OAuth verified by main (client A30 AI Executive, readonly scopes, aliwakkaf103@gmail.com): 11.1.1/11.1.3/11.2.2 flipped to done; 11.1.2 stays partial (refresh awaits first expiry). Morning brief gains a «مواعيد اليوم» section for linked users only, silently skipped otherwise.
v4.50: «شو أقرب موعد» (item 11.2.6) answers the next upcoming event within 7 days from the live calendar, relative Levantine labels, same encrypted tokens and calm 401 handling as the verified parent path.
v4.51: sunrise/sunset questions (item 8.3.10) answered from the same keyless Aladhan feed via app/sun.py, SunSkill right after PrayerSkill, one or both times with remaining-time for today.
v4.52: incident questions by fingerprint are answered only from the stored op_errors record (Operator.incident_answer, wired in projectbot before the model); unknown fingerprint plus incident-flavored question gets an honest not-recorded line. Fixes the confabulation reported by the deploy lead.
v4.53: «مواعيد الأسبوع» (item 11.2.7) lists the next 7 days of events from the live calendar grouped by day with relative labels, same encrypted tokens and calm 401 handling.
v4.54: Islamic occasion questions (item 8.3.11) answered from the same keyless Aladhan gToH holidays field via app/occasions.py, OccasionsSkill right after HijriSkill, honest no-occasion line with the real hijri date.
GitHub Models are off by default (live probe: endpoint answered plain "OK"); set MODEL_GITHUB_FAST/DEEP to retry.
Admin API (owner token): `/admin/status`, `/admin/ask`, `/admin/probe-models`.
