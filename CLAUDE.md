# warnbot

Records WARN Act layoff notices from state agencies, publishes them as a site with feeds, and posts a weekly top ten to Mastodon.

## Commands

- Install: `uv sync`
- Test: `uv run pytest` (network tests: `-m live`) · Types: `uv run mypy` · Lint/format: `uv run ruff check` / `uv run ruff format`
- Run: `uv run --env-file .env warnbot run --dry-run` (another state: `--state TX`) · Site: `uv run warnbot site --out public` · Weekly post: `uv run --env-file .env warnbot weekly --dry-run`

## Layout

- `src/warnbot/cli.py` commands (Typer) · `job.py` run lock, run record, failure alert
- `company.py` company keys from names as filed, rows grouped by company within a state · `site.py` the public site (page, Atom feeds, data files; `site_assets/tokens.css` is vendored from Sparky-code/templates) · `usmap.py` the page's map (`site_assets/us-states.json` from `ops/us_states.py`) · `mapimage.py` the week's map as a picture for the weekly post · `weekly.py` the weekly top-ten post
- `db.py` SQLite connection and the numbered migration list · `data/` local SQLite (git-ignored)
- `pipeline.py` one run for one state: `sources/` (one source per state; `ca.py` uses `fetch.py` to find + download the EDD report and `parse.py` to read it; the other states' modules read their agencies' own publications and are recorded, not posted) → `store.py` (rows, notices, statuses, per state) → `format.py` → `mastodon.py`
- `tests/` pytest (`conftest.py` builds EDD-shaped workbooks; `web.py` stands in for the agencies' sites; `test_every_source.py` is what holds for every state, so a new source needs a fixture listed there, and `test_sources_xx.py` only what is particular to it; `test_live.py` hits the real sites, never posts) · `.github/workflows/scheduled.yml` schedule · `ops/state.sh` state branch
- `worker/` Cloudflare Worker that relays the EDD report (EDD answers GitHub's runners with 403); the scheduled run reads it through the `WARNBOT_REPORT_URL` variable. Deploy: `cd worker && npx wrangler deploy`

## Rules

- Commits: `type(scope)!: Imperative subject` (feat, fix, refactor, docs, test, chore, build, ci), at most 72 characters, optional body saying why. No Co-Authored-By trailers or session IDs. The commit-msg hook enforces this.
- Settings come from environment variables only (`.env`, never committed; keep `.env.example` current).
- New dependencies with `uv add` (dev tools: `uv add --dev`). Keep `uv.lock` committed.
- Schema changes go through a new numbered migration, never ad-hoc changes.
- Jobs are safe to re-run, hold the run lock, honour `--dry-run` and the per-run cap for anything that posts or sends, record each run, and exit non-zero on failure.
- The scheduled run keeps its SQLite state on the `state` branch, which is public with the repo: keep the state small and free of secrets. Don't also schedule it elsewhere; two runners would each post from their own state.
- Never do a real (non-dry) run against Mastodon without the owner's go-ahead: it posts publicly.
