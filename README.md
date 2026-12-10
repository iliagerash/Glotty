# Glotty

An AI-first Spanish tutor for English speakers. The spec is [`Glotty_Concept.md`](Glotty_Concept.md). [`REVIEW.md`](REVIEW.md) explains why the first implementation was rebuilt.

**AI-first, as built here:** the LLM writes everything the learner reads and interprets everything the learner writes. Learner state, the insight gate, the policy and the event log are deterministic code. The LLM proposes and reads; the code decides and records.

## Where things stand

The rebuild follows the concept's build order (§49), each step gated by measurement. `Glotty AI-First Rebuild Plan.md` has the steps, the measurements and the decisions. Since 2026-10-23 errors are detected by native-language models (a frozen minimal-pair rule) and an LLM only explains them; the backend moved to Python (FastAPI and Postgres). `Implementation_Plan.html` describes the first attempt and is superseded.

## Layout

| Folder | What |
|---|---|
| `backend/` | The Python package `glotty`: the API (FastAPI: auth, `/v1/detect`), the detector, the LLM gateway and explainer, the database (SQLAlchemy, Alembic), and the data pipeline as a CLI. See [`backend/README.md`](backend/README.md). |
| `apps/web/` | The Next.js web app: sign-in and account pages, the detector to try. No database and no domain logic: it calls the API. |
| `packages/api/` | The API client shared by web and (later) mobile, typed from the backend's OpenAPI schema. |
| `data/`, `prompts/` | Language packs, taxonomy, anchor sets, corpora; prompts. Read by the backend. |

The database is Postgres. The `events` table is append-only: triggers reject UPDATE, DELETE and TRUNCATE, except the erasure that account deletion runs.

## Setup

```bash
cp .env.example .env            # database URLs, GLOTTY_JWT_SECRET, model tiers
npm install                     # the web app and the API client (npm workspaces)
cd backend && uv sync --extra ml && uv run alembic upgrade head && uv run glotty db seed
uv run uvicorn glotty.api.app:app --reload     # the API on :8000
npm run dev                     # from the repository root: the web app on :3000
```

After changing an endpoint, `npm run api:generate` regenerates the client's types from the backend. Deploying to the server: `backend/deploy/deploy.sh` (first-time steps in the backend README).

## Evaluator workflow

Since Workflow v2 (2026-10-21) and the backend split (2026-10-23), the evaluator lives in `backend/` (`glotty` CLI); `Glotty AI-First Rebuild Plan.md` has the measurements and decisions.

- **Detection** is decided by native-language models scoring each target form against its counterpart, with a frozen per-concept threshold (`glotty.detect`, rule `lm-rule/v1`). `glotty detector check` reproduces the measurement.
- **Explanation**: an LLM through the provider-agnostic gateway (`glotty.ai`, Workers AI) explains a detected error and gives its diagnosis code (`glotty.explain`, kimi-k2.6, the strong tier). It never decides whether a form is wrong. `glotty explain bench` compares models.
- **Governance**: one judge, OpenAI through its official SDK (`glotty.governance`: `OPENAI_API_KEY`, `GLOTTY_GOVERNANCE_MODEL`, optional `GLOTTY_GOVERNANCE_EFFORT`), offline only. It filters instructors' preference corrections, drafts taxonomies, and writes reference codes. Gemini (judge b) was dropped on 2026-10-23.
- **Data pipeline**, in the order a new concept needs it: `glotty corpus prep`, `anchors import`, `pool export`, `errors verify`, `taxonomy draft`, `codes train`, `lm pairs` / `score` / `rule`.

Reasoning models take an effort suffix, e.g. `cloudflare:@cf/openai/gpt-oss-120b#low` (sent as `reasoning_effort`). For the tiers, put the effort in `GLOTTY_EFFORT_FAST`/`GLOTTY_EFFORT_STRONG` instead: `#` starts a comment in `.env` files, which drops the suffix.

The gold set and anchor sets live in `data/gold`, versioned in git. The synthetic-gold scripts (`gold:*`) and the LLM-verdict `bench` were removed with the TypeScript pipeline on 2026-10-23; they stay in git history.

## Tests

```bash
cd backend && uv run pytest     # the backend; database tests need TEST_DATABASE_URL
npm run typecheck               # the web app and the API client
```
