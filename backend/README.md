# Glotty backend

The Python package `glotty`: domain logic, the evaluator, the native-LM detector and the pipeline CLI, served by FastAPI. See "Backend split" in `Glotty AI-First Rebuild Plan.md` for the plan and the order of the port.

## Setup

```
cd backend
uv sync                 # API, CLI and dev tools
uv sync --extra ml      # plus spaCy, PyTorch and transformers (language core, detector)
```

Settings come from the environment and the repository's `.env` (shared with the web app): `DATABASE_URL` (Postgres, the `glotty_api` role), and optionally `GLOTTY_DATA_DIR` and `GLOTTY_PROMPTS_DIR`, which default to the repository's `data/` and `prompts/`.

## Run

```
uv run uvicorn glotty.api.app:app --reload   # API on :8000, /health
uv run glotty info                           # CLI
uv run pytest                                # tests
uv run ruff check . && uv run ruff format --check .
```

`uv run glotty --help` lists every command. `uv sync` drops extras it isn't given, so after `uv add` run `uv sync --extra ml` again to keep spaCy and PyTorch.

| Command | What it does |
|---|---|
| `detector check --split dev` | Reproduce the measured detector on the anchors |
| `explain bench` | Compare explainer models: codes against the judge, explanations graded blind |
| `corpus prep --source <clone>` | Corpus input and spaCy annotation under `data/morph` (resumable) |
| `anchors import --concept <key> --split dev\|heldout` | Sample a concept's anchor set from native corrections |
| `pool export` | The training pool of corrected errors (`data/train/<corpus>-pool.jsonl`) |
| `errors verify` | The judge filters instructors' preference corrections (cached; idempotent) |
| `taxonomy draft --concept <key>` | Draft a concept's codes from real errors (approve by copying the draft) |
| `codes train` | Code every pool error against the approved taxonomy (resumable) |
| `lm pairs` / `lm score` / `lm rule` | Minimal pairs, native-LM margins and the frozen rule, to set a concept's threshold on dev |
| `ai models` / `ai ping` | Workers AI models on the account; one explainer call per tier |
| `items generate --concept <key>` | Draft practice items with the strong model; keep those that pass structure, morphology and the judge (`data/items/<lang>/`) |
| `items measure` | The frozen detector rule on the kept items (loads Qwen and BETO: run it on the server) |
| `items speed` | The synchronous verdict's latency on synthetic answers (budget: p95 under 200 ms) |

## Database

Tables are SQLAlchemy models (`glotty.models`, schemas `public` and `auth`); migrations are Alembic (`migrations/`).

```
uv run alembic upgrade head                        # as DATABASE_MIGRATION_URL (the owner), else DATABASE_URL
uv run glotty db seed                              # taxonomy codes, the concept graph and the practice items; idempotent
uv run alembic revision --autogenerate -m "..."    # after changing glotty.models; review the file
```

- `events` is append-only: triggers reject UPDATE, TRUNCATE and DELETE; the one exception is `public.erase_user_events(user)`, which account deletion calls.
- Tests that need Postgres (marked `db`) use `TEST_DATABASE_URL`, a database of their own (e.g. `glotty_test`); each test runs in a transaction that is rolled back. Without it they are skipped.
- One-time, on the server: `deploy/postgres-setup.sql` creates the `glotty` database, the `glotty_owner` role (migrations) and the `glotty_api` role (the API). The first migration grants the API role the auth tables and withholds UPDATE and DELETE on `events`.

## API

`uv run uvicorn glotty.api.app:app --reload` serves `/health`, `/v1/auth/*`, `/v1/detect` and `/v1/items` (practice items, and the synchronous verdict on an answer); OpenAPI at `/docs`. It needs `GLOTTY_JWT_SECRET` (and `GLOTTY_EMAIL_BACKEND`, `console` in development); see `.env.example`.

## Deploy

The server runs the API and the web app as systemd services, by IP and port for now (no domain, no TLS): the web app on `:3000`, the API on `:8100`. Every deploy, from the repository root:

```
backend/deploy/deploy.sh
```

It copies the code and data, runs `uv sync --extra ml`, the migrations and the seed, builds the web app against the API's address, and restarts both services.

First time only, on the server:

1. **Database:** `sudo -u postgres psql -v owner_password="'…'" -v api_password="'…'" -f ~/glotty/backend/deploy/postgres-setup.sql`, before the first migration: the migration grants the API role only if it exists.
2. **Settings:** copy `backend/deploy/server.env.example` to `~/glotty/.env`, fill it in, `chmod 600`. Plain HTTP means `GLOTTY_COOKIE_SECURE=false`, and Google and Apple sign-in wait for a domain with HTTPS. Until then, limit ports 3000 and 8100 to your own address if you can.
3. **Services:** `sudo cp ~/glotty/backend/deploy/glotty-{api,web}.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable glotty-api glotty-web`, then run `deploy.sh` (which starts them).

Logs: `journalctl -u glotty-api -f`, `journalctl -u glotty-web -f`.
