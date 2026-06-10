# Startup Bot Orchestrator

One backend (FastAPI + aiogram 3) that runs several language-specific Telegram
bots for a startup incubator, plus a Telegram **admin bot**. Core purpose:
collect users and send broadcasts. OpenAI (`gpt-4o-mini`) is used only to reply
to long messages (> 100 chars).

- **Public bots:** RU, KZ, EN. **Admin bot:** separate token.
- **RU** users can be imported once from the legacy JSON export before launch.
- Transport: **webhooks** (needs a public HTTPS URL).

## Bot behaviour (per language)

- `/start` → save user, send the welcome text + the link block.
- message ≤ `LONG_MESSAGE_THRESHOLD` (100) chars → template reply + link block.
- message > threshold → short AI reply + link block (falls back to the template
  if OpenAI errors/times out, so the user always gets a reply).

All texts, links and the GPT prompt are editable in the DB via the admin bot —
no code changes or redeploys needed.

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # then fill it in
```

Required in `.env`: `DATABASE_URL`, `BOT_TOKEN_RU`, `BOT_TOKEN_KZ`, `BOT_TOKEN_EN`,
`ADMIN_BOT_TOKEN`, `ADMIN_IDS`, `ADMIN_PASSWORD`, `OPENAI_API_KEY`,
`WEBHOOK_BASE_URL`. Bots are created via [@BotFather](https://t.me/BotFather);
`ADMIN_IDS` are your numeric Telegram user id(s) (ask [@userinfobot](https://t.me/userinfobot)).

## Database

```bash
alembic upgrade head          # create schema (production)
python -m app.seed            # seed default texts/links (idempotent)
```

In `APP_ENV=dev` the app also runs `create_all` + seeding automatically on
startup, so you can skip Alembic locally.

## Import legacy RU users

If you have the JSON export from the old Russian bot and the same bot token,
import those chat ids into the RU audience:

```bash
python -m app.scripts.import_ru_export vladimirpopov-92cd1-export.json
python -m app.scripts.import_ru_export vladimirpopov-92cd1-export.json --apply
```

The first command is a dry-run. The current export contains 881 importable RU
users. The import skips Telegram's service chat `777000`, normalizes
usernames/names from both old field formats, and leaves the export's reminder
schedule unused. Starting the bot does not import the JSON automatically; run
the `--apply` command once against the production database.

## Deploy on Vercel + Supabase

Use the Supabase transaction-pooler connection string for `DATABASE_URL`. Plain
`postgresql://...` URLs are normalized to `postgresql+asyncpg://...` by the app.
In `APP_ENV=prod`, SQLAlchemy uses `NullPool` and disables asyncpg prepared
statement caches for Supabase pooler compatibility.

Set these Vercel environment variables:

```bash
DATABASE_URL=...
BOT_TOKEN_RU=...
BOT_TOKEN_KZ=...
BOT_TOKEN_EN=...
ADMIN_BOT_TOKEN=...
ACTIVE_LANGUAGES=RU,KZ,EN
WEBHOOK_BASE_URL=https://your-vercel-domain.vercel.app
WEBHOOK_SECRET_RU=...
WEBHOOK_SECRET_KZ=...
WEBHOOK_SECRET_EN=...
WEBHOOK_SECRET_ADMIN=...
ADMIN_IDS=...
ADMIN_PASSWORD=...
OPENAI_API_KEY=...
BROADCAST_BATCH_SIZE=20
APP_ENV=prod
MANAGE_WEBHOOKS_ON_STARTUP=false
SEED_ON_STARTUP=false
CRON_SECRET=...
```

Production setup order:

```bash
alembic upgrade head
python -m app.seed
python -m app.scripts.import_ru_export vladimirpopov-92cd1-export.json --apply
vercel deploy --prod
python -m app.scripts.manage_webhooks set
```

The Vercel app exposes `/internal/cron/broadcasts` for queued broadcasts. Vercel
Hobby cannot run frequent Cron Jobs, so `.github/workflows/process-broadcast-queue.yml`
calls that endpoint every 5 minutes through GitHub Actions instead. Add these
GitHub repository secrets:

```bash
CRON_SECRET=... # same value as Vercel CRON_SECRET
BROADCAST_CRON_URL=https://your-vercel-domain.vercel.app/internal/cron/broadcasts
```

The endpoint expects `Authorization: Bearer $CRON_SECRET` or
`X-Cron-Secret: $CRON_SECRET`. You can also trigger it manually from GitHub's
Actions tab with `workflow_dispatch`. Keep `BROADCAST_BATCH_SIZE` modest on
Vercel Hobby because the function duration is shorter than Pro.

Webhook registration is explicit in production. Do not enable startup webhook
management on Vercel, because serverless shutdowns can otherwise delete
Telegram webhooks.

## Run (local, with webhooks via a tunnel)

```bash
ngrok http 8000                       # copy the https URL into WEBHOOK_BASE_URL
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

On startup the app registers a webhook per bot. Check it worked:

```bash
curl http://localhost:8000/health
# {"status":"ok","db":true,"active_languages":["KZ","EN"]}

# Per bot (replace <TOKEN>):
curl "https://api.telegram.org/bot<TOKEN>/getWebhookInfo"
```

## Admin bot

Open your admin bot in Telegram, send `/start`, enter `ADMIN_PASSWORD`. Menu:

- **📊 Статистика** — total + per-language user counts.
- **📣 Рассылка** — pick audience (All/RU/KZ/EN) → enter text → *test* (sent only
  to you) or *send* → confirmation with recipient count → delivered/failed/blocked
  report. Queued broadcasts are processed by the GitHub Actions scheduler.
- **🔗 Ссылки** — edit ChatGPT/Gemini/Claude resource links per language.
- **📝 Тексты** — edit welcome / template / link-block header / GPT prompt per language.

## Project layout

```
app/
  main.py            FastAPI app + lifespan
  config.py          settings (env), active languages, secrets
  enums.py           Language / UserStatus / Audience
  db/                base, async engine/session, ORM models
  bots/              registry, middlewares, public + admin handlers
  routers/           webhook + health endpoints
  services/          users, content (cached), ai, broadcast
  seed.py            default content/links
alembic/             migrations
```
