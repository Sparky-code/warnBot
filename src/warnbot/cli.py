"""Command line: `warnbot run`, `intro`, `account` and `status`."""

from __future__ import annotations

import datetime as dt
import os
from pathlib import Path
from typing import Annotated

import httpx
import typer

from . import db, pipeline, sources
from .job import JobContext, ntfy_notifier, run_job
from .store import Store

HELP = "Records WARN Act layoff notices from state agencies; builds a site and a weekly post."

app = typer.Typer(help=HELP, no_args_is_help=True)


@app.command()
def run(
    dry_run: Annotated[
        bool, typer.Option(help="Show what would be posted; change nothing.")
    ] = False,
    max_items: Annotated[
        int, typer.Option("--max", min=1, help="Most notices to post in this run.")
    ] = 20,
    report_url: Annotated[
        str | None,
        typer.Option(
            help="Report URL instead of finding it on the EDD page [env: WARNBOT_REPORT_URL]."
        ),
    ] = None,
    file: Annotated[
        Path | None,
        typer.Option(exists=True, dir_okay=False, help="Local report file (.xlsx; Texas: .json)."),
    ] = None,
    state: Annotated[
        str, typer.Option(help="State to run, by USPS code. Only California is posted.")
    ] = "CA",
) -> None:
    """Do one run for one state: fetch its report, record new notices, post them."""
    try:
        state = sources.get(state).state
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from None
    if report_url and file:
        raise typer.BadParameter("use --report-url or --file, not both")
    if not file and state == "CA":
        # e.g. the relay in worker/, where EDD refuses the machine's own requests
        report_url = report_url or os.environ.get("WARNBOT_REPORT_URL") or None

    conn = db.connect()

    def work(ctx: JobContext) -> str:
        summary = pipeline.run(
            conn,
            max_posts=ctx.max_items,
            dry_run=ctx.dry_run,
            report_url=report_url,
            report_file=file,
            state=state,
            log=ctx.log,
        )
        return pipeline.describe(summary)

    try:
        ok = run_job(
            # the record and the failure alert say which state, apart from California's
            "run" if state == "CA" else f"run {state}",
            work,
            conn=conn,
            lock_path=Path("data/run.lock"),
            dry_run=dry_run,
            max_items=max_items,
            notify=ntfy_notifier(),
            log=typer.echo,
        )
    finally:
        conn.close()
    if not ok:
        raise typer.Exit(1)


@app.command()
def intro(
    dry_run: Annotated[bool, typer.Option(help="Show the post; post nothing.")] = False,
) -> None:
    """Post the account's intro once; later runs see it was posted and skip."""
    from .format import INTRO
    from .mastodon import post_status

    conn = db.connect()

    def work(ctx: JobContext) -> str:
        result = post_intro(ctx)
        ctx.log(result)
        return result

    def post_intro(ctx: JobContext) -> str:
        done = conn.execute("SELECT status_id FROM announcements WHERE key = 'intro'").fetchone()
        if done:
            return f"intro already posted (status {done['status_id']})"
        ctx.log(INTRO)
        if ctx.dry_run:
            return "would post the intro"
        status = post_status(INTRO, idempotency_key="warnbot-intro")
        conn.execute(
            "INSERT INTO announcements (key, status_id) VALUES ('intro', ?)", (status["id"],)
        )
        conn.commit()
        return f"posted the intro: {status.get('url') or status['id']}"

    try:
        ok = run_job(
            "intro",
            work,
            conn=conn,
            lock_path=Path("data/run.lock"),
            dry_run=dry_run,
            max_items=1,
            notify=ntfy_notifier(),
            log=typer.echo,
        )
    finally:
        conn.close()
    if not ok:
        raise typer.Exit(1)


@app.command()
def site(
    out: Annotated[Path, typer.Option(help="Folder to write the site into.")] = Path("public"),
    url: Annotated[
        str | None, typer.Option(help="The site's public address [env: WARNBOT_SITE_URL].")
    ] = None,
) -> None:
    """Build the public site (page, feeds, data files) from the state. Posts nothing."""
    from . import site as builder
    from . import usmap
    from . import weekly as post

    conn = db.connect()
    try:
        today = dt.datetime.now(dt.UTC).date()
        store = Store(conn)
        rows = store.recent_rows((today - dt.timedelta(days=builder.DAYS)).isoformat())
        # Lead with the last complete week, as the weekly post does; until the
        # first such week has ended, with the week so far.
        start, end = post.week_of(today)
        complete = start >= post.FIRST_WEEK
        if not complete:
            start, end = end, today + dt.timedelta(days=1)
        before = start - dt.timedelta(days=7)
        week = builder.Week(
            start=start,
            end=end,
            rows=store.new_rows(start.isoformat(), end.isoformat()),
            complete=complete,
            previous=(
                store.new_rows(before.isoformat(), start.isoformat())
                if before >= post.FIRST_WEEK
                else None
            ),
            context=store.recent_rows((start - dt.timedelta(days=60)).isoformat()),
            joined=[
                r[0]
                for r in conn.execute(
                    "SELECT state FROM rows GROUP BY state"
                    " HAVING substr(MIN(first_seen), 1, 10) >= ?"
                    " AND substr(MIN(first_seen), 1, 10) < ? ORDER BY state",
                    (start.isoformat(), end.isoformat()),
                )
            ],
        )
        # The map: the week above, then this month, six months and the year,
        # none reaching back past 1 January.
        label = "Last week" if complete else "This week"
        span = f"{builder._date(start)} to {builder._date(end - dt.timedelta(days=1))}"
        year = store.recent_rows(dt.date(today.year, 1, 1).isoformat())
        periods = usmap.windows(today, year, (label, span, week.rows))
        address = url or os.environ.get("WARNBOT_SITE_URL") or builder.SITE_URL
        have = {r[0] for r in conn.execute("SELECT DISTINCT state FROM rows")}
        counts = builder.build(rows, out, address, week, periods, have)
    finally:
        conn.close()
    typer.echo(
        f"wrote {out}: {counts['rows']} rows, {counts['states']} states, {counts['days']} days"
    )


@app.command()
def weekly(
    dry_run: Annotated[bool, typer.Option(help="Show the post; post nothing.")] = False,
    week: Annotated[
        str | None, typer.Option(help="A day in the week to post, YYYY-MM-DD (default: last week).")
    ] = None,
    by: Annotated[
        str, typer.Option(help="'seen': new to warnBot that week. 'notice': dated that week.")
    ] = "seen",
    corrected: Annotated[
        bool,
        typer.Option(
            help="Post the week again, marked as corrected, in place of a wrong post"
            " the owner has deleted. Needs --week."
        ),
    ] = False,
    picture: Annotated[
        Path | None, typer.Option(help="Also save the week's map picture here (PNG).")
    ] = None,
) -> None:
    """Post the week's ten largest layoffs across all states, once per week."""
    if corrected and not week:
        raise typer.BadParameter("--corrected needs --week: which week to post again")
    from . import mapimage
    from . import weekly as post
    from .company import group
    from .mastodon import post_status, upload_image

    if week:
        day = dt.date.fromisoformat(week)
        start = day - dt.timedelta(days=day.weekday())
        end = start + dt.timedelta(days=7)
    else:
        start, end = post.week_of(dt.datetime.now(dt.UTC).date())
    key = post.week_key(start)
    address = os.environ.get("WARNBOT_SITE_URL") or None
    conn = db.connect()

    def work(ctx: JobContext) -> str:
        done = conn.execute("SELECT status_id FROM announcements WHERE key = ?", (key,)).fetchone()
        if done and not corrected:
            return f"{key} already posted (status {done['status_id']})"
        fixed = conn.execute(
            "SELECT status_id FROM announcements WHERE key = ?", (f"{key}:corrected",)
        ).fetchone()
        if corrected and fixed:
            return f"{key} correction already posted (status {fixed['status_id']})"
        if start < post.FIRST_WEEK and not week:
            return f"{key} is before the weekly post began ({post.FIRST_WEEK}); nothing to post"
        store = Store(conn)
        rows = store.new_rows(start.isoformat(), end.isoformat(), by=by)
        context = store.recent_rows((start - dt.timedelta(days=60)).isoformat())
        groups = group(rows, seen_in=context)
        if not groups:
            return f"{key}: no new notices, nothing to post"
        text = post.format_week(groups, start, address, corrected=corrected)
        ctx.log(text)
        # The week's map goes with the post; if it cannot be drawn or
        # uploaded, the list still goes out, without it.
        have = {r[0] for r in conn.execute("SELECT DISTINCT state FROM rows")}
        try:
            image = mapimage.render(groups, start, end, have, address)
        except Exception as exc:  # the post matters more than its picture
            image = None
            ctx.log(f"could not draw the week's map: {exc!r}")
        if image is not None:
            ctx.log(f"picture: {image.alt}")
            if picture:
                picture.write_bytes(image.png)
        name = f"{key}:corrected" if corrected else key
        if ctx.dry_run:
            return f"would post {name}: {len(groups)} companies" + (
                ", with the map" if image else ""
            )
        media = []
        if image is not None:
            try:
                media.append(upload_image(image.png, image.alt))
            except (RuntimeError, httpx.HTTPError) as exc:
                ctx.log(f"could not upload the week's map, posting without it: {exc!r}")
        status = post_status(text, idempotency_key=f"warnbot-{name}", media_ids=media)
        conn.execute(
            "INSERT INTO announcements (key, status_id) VALUES (?, ?)", (name, status["id"])
        )
        conn.commit()
        return f"posted {name}: {status.get('url') or status['id']}"

    try:
        ok = run_job(
            "weekly",
            work,
            conn=conn,
            lock_path=Path("data/run.lock"),
            dry_run=dry_run,
            max_items=1,
            notify=ntfy_notifier(),
            log=typer.echo,
        )
    finally:
        conn.close()
    if not ok:
        raise typer.Exit(1)


@app.command()
def account() -> None:
    """Show the Mastodon account the token posts as (posts nothing)."""
    from .mastodon import account as whoami

    try:
        typer.echo(whoami())
    except (RuntimeError, httpx.HTTPError) as exc:
        typer.echo(f"Mastodon check failed: {exc}", err=True)
        raise typer.Exit(1) from None


@app.command()
def status(limit: int = 10) -> None:
    """Show recent runs."""
    conn = db.connect()
    try:
        rows = conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        notices = Store(conn).counts()
    finally:
        conn.close()
    typer.echo("notices: " + (", ".join(f"{k} {v}" for k, v in sorted(notices.items())) or "none"))
    for r in rows:
        state = "running" if r["ok"] is None else ("ok" if r["ok"] else "FAILED")
        dry = " (dry run)" if r["dry_run"] else ""
        typer.echo(f"{r['started_at']}  {r['job']}  {state}{dry}  {r['detail'] or ''}")
