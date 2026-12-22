# warnBot

Records WARN Act layoff notices from state agencies, publishes them as a
site with feeds, and posts a weekly top ten to Mastodon.

- Site, feeds and data: https://sparky-code.github.io/warnBot/
- States: Alabama, Alaska, Arizona, California, Delaware, District of Columbia, Florida, Georgia, Idaho, Illinois, Indiana, Iowa, Kansas, Kentucky, Maine, Maryland, Massachusetts, Mississippi, Montana, Nebraska, New Jersey, New York, North Carolina, North Dakota, Ohio, Oregon, Pennsylvania, Rhode Island, South Carolina, South Dakota, Texas, Utah, Vermont, Virginia, Washington, Wisconsin

## How it works

Each scheduled run:

1. **Reads each state's notices** (`src/warnbot/sources/`, one module per
   state) from the agency's own publication: `warnbot run --state TX`.
   California's report comes through a small relay (`worker/`, a Cloudflare
   Worker) set in `WARNBOT_REPORT_URL`, because EDD answers GitHub's runners
   with 403. A state that fails is that state's failure alone.
2. **Records new rows** (`store.py`) in a SQLite file, `data/warnbot.db`,
   kept on the `state` branch between runs. Rows are grouped into notices;
   what identifies a filing differs by state, so a source can say it itself.
   Rows are never deleted, even when an agency takes them back out.
3. **Builds the site** (`site.py`, `company.py`): the last 60 days as a page,
   Atom feeds (all states and one per state) and JSON/CSV, published to
   GitHub Pages. One employer's notices in a state are one line, with the
   other states it filed in. A map (`usmap.py`) leads the page: states
   shaded by employees affected last week, this month, over six months or
   the year so far.
4. **Posts the week** (`weekly.py`, `mastodon.py`): once per week, the ten
   largest layoffs of the last complete week across all states, with a link
   to the site and a picture of that week's map (`mapimage.py`, with alt
   text giving each state's figures). The post sends an `Idempotency-Key`
   and is recorded, so it cannot go out twice.

```
WARN layoff notices, week of Nov 30: 30 companies in 6 states, 3,877 employees.

1. Federal Express Corporation, CA: 693
2. Wisk Aero LLC, CA: 477
…
20 more and the detail: https://sparky-code.github.io/warnBot/
#WARNAct #layoffs
```

Until 2026-12-11 the bot covered California only and posted each notice on
its own; the pipeline can still do that for a source that asks for it.

The job runner (`job.py`) holds a lock so runs can't overlap, records every
run in the database (`warnbot status`), and sends an ntfy push notification
when a run fails. `data/warn_report_sample.csv` is a sample of older (2022)
report data.

## Status

Revived 2026-10-19 after being dormant since 2023. On 2026-11-22 the Google
Sheet store was replaced with SQLite and the pipeline was finished. On
2026-11-28 it moved to the standard Python CLI shape (uv, Typer, httpx, run
lock and run records), scheduled on GitHub Actions. A live dry run against
the EDD report seeds about 590 notices. No Google credentials are needed any more.

## Roadmap

- [x] Replace the Google Sheet with a local SQLite store
- [x] Find the current report automatically; parse by header name
- [x] Find new notices, format one post per notice, post and record them
- [x] Run lock, run records, failure alerts, GitHub Actions schedule
- [ ] Delete the old Google service account in Google Cloud (its key was
      committed in this repo's history; nothing uses it now)
- [ ] Connect the account (Actions variable and secret)
- [ ] First run on Actions seeds the state; the next new notice is the first real post

## Setup

Needs [uv](https://docs.astral.sh/uv/) (it installs Python 3.14 itself) and lefthook.

```bash
uv sync
lefthook install
cp .env.example .env   # fill in the Mastodon host and token
```

Settings come only from the environment; `.env` is never committed.

## Usage

```bash
uv run --env-file .env warnbot run --dry-run   # show what would be posted; changes no notices
uv run --env-file .env warnbot run             # first run seeds; later runs post new notices
uv run --env-file .env warnbot run --max 1     # cap the posts for this run
uv run --env-file .env warnbot run --file report.xlsx   # use a local report
uv run --env-file .env warnbot status          # notice counts and recent runs
uv run --env-file .env warnbot account         # which Mastodon account the token posts as
```

### Schedule

`.github/workflows/scheduled.yml` is scheduled daily at 22:17 Pacific time
(`America/Los_Angeles`, so it follows daylight saving) on GitHub Actions, so it
doesn't depend on any machine being on. GitHub has been starting scheduled runs
about 8 hours late, so the run is set the evening before to post around 06:00. Each run restores the SQLite database
from the `state` branch and saves it back afterwards
(`ops/state.sh`). The state is public like the repo; it holds only public WARN
data and run records. Run it by hand from the Actions tab (Run workflow);
manual runs are dry runs unless you untick the box. Choose the `intro` job to
post the account's intro (`warnbot intro`); it posts once and then skips. Choose
`weekly` with a `week` (a day in it) to post that week; tick `corrected` to
post it again, marked "Corrected:", after deleting a wrong post for it.

Settings, under Settings → Secrets and variables → Actions:

| Name | Kind | Value |
|---|---|---|
| `MASTODON_HOST` | variable | the instance URL, e.g. `https://mastodon.example` |
| `MASTODON_TOKEN` | secret | access token with only `write:statuses` and `read:accounts` |
| `NTFY_URL` | secret (optional) | ntfy topic URL for failure pushes |

GitHub emails you when a run fails, and so does ntfy if `NTFY_URL` is set.
GitHub pauses schedules in public repos after 60 days without activity; the
state commits count as activity.

The setup is done only when a run **started by the schedule** has appeared;
a manual run proves the job works, not the schedule. GitHub doesn't list the
schedules it has registered, and a registration can be lost (for example
during a GitHub Actions incident) while manual runs keep working. After the
first cron time, this must print 1 or more:
`gh api "repos/<owner>/<repo>/actions/runs?event=schedule" --jq .total_count`.
If it prints 0, disable and re-enable the workflow
(`gh workflow disable "Scheduled run"`, then `gh workflow enable "Scheduled run"`)
to register it again, or push a change to the workflow file.

After every run, failed or not, `ops/heartbeat.sh` re-arms a dead man's switch (the workflow's last step):
it schedules an ntfy alert, "warnbot missed its schedule",
`NTFY_DEADMAN_AFTER` ahead (26h), replacing the one the previous run
scheduled. While runs keep coming, nothing is delivered; when the schedule
stops firing, the alert arrives. A manual dry run only logs what it would
schedule. It needs `NTFY_URL` and an ntfy server of version 2.16 or later.
Keep the delay above the schedule's interval, and at most 3 days on ntfy.sh.

## Development

```bash
uv run pytest               # tests (network tests: uv run pytest -m live)
uv run mypy                 # type check
uv run ruff check           # lint
uv run ruff format          # format
```

Hooks run format and lint on commit, and typecheck and tests on push. Commit
messages follow `type(scope): Imperative subject` (see `CLAUDE.md`).
