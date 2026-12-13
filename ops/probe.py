"""Ask each state site that refused warnBot elsewhere whether it answers from here.

The sites in TARGETS turned away requests sent from the owner's machine,
which is outside the United States. The scheduled run leaves from GitHub's
runners, so this asks from one: robots.txt first, then the WARN page unless
robots.txt disallows it, once each, with warnBot's own user agent. It
prints what came back and changes nothing. Run by hand:

    uv run python ops/probe.py            # every state
    uv run python ops/probe.py TN CO      # some

A refusal is reported, never worked around: no other user agent, no retry.
"""

from __future__ import annotations

import datetime as dt
import os
import re
import sys
import time
from urllib import robotparser
from urllib.parse import urlsplit

import httpx

from warnbot import fetch

YEAR = dt.datetime.now(dt.UTC).year
PAUSE = 2  # seconds between requests
TIMEOUT = 30

# State -> the agency's WARN page (the list itself where the agency page only links to it),
# or several addresses to try on one host.
TARGETS: dict[str, str | tuple[str, ...]] = {
    "CO": "https://cdle.colorado.gov/employers/layoff-separations/layoff-warn-list",
    "CT": (
        "https://dolpublicdocumentlibrary.ct.gov/",
        "https://dolpublicdocumentlibrary.ct.gov/CsblrCategory?prefix=%2Frapid_response%2Fwarn_documents",
    ),
    "DE": (
        "https://joblink.delaware.gov/search/warn_lookups/new",
        "https://joblink.delaware.gov/warn_info",
    ),
    "ID": (
        "https://www.labor.idaho.gov/wp-content/uploads/publications/WARNNotice.pdf",
        "https://www.labor.idaho.gov/wp-content/uploads/2026/07/Idaho-WARN-Notices-7.9.26.pdf",
    ),
    "KS": "https://www.kansasworks.com/search/warn_lookups/new",
    "KY": "https://kcc.ky.gov/Pages/News.aspx",
    "LA": "https://www.laworks.net/",
    "ME": "https://joblink.maine.gov/warn_info",
    "MI": "https://www.michigan.gov/leo/bureaus-agencies/wd/data-public-notices/warn-notices",
    "MN": "https://mn.gov/deed/business/layoff-resources/warn-archive/",
    "MO": f"https://jobs.mo.gov/warn/{YEAR}",
    "MS": "https://mdes.ms.gov/information-center/warn-information/",
    "NE": "https://dol.nebraska.gov/ReemploymentServices/LayoffServices/LayoffsAndDownsizingWARN",
    "NM": "https://www.dws.nm.gov/Rapid-Response",
    "NV": "https://detr.nv.gov/Page/WARN",
    "OR": "https://ccwd.hecc.oregon.gov/Layoff/WARN",
    "RI": "https://dlt.ri.gov/employers/worker-adjustment-and-retraining-notification-warn",
    "TN": "https://www.tn.gov/workforce/general-resources/major-publications0/"
    "major-publications-redirect/reports.html",
    "UT": "https://jobs.utah.gov/employer/business/warnnotices.html",
    "VT": "https://www.vermontjoblink.com/search/warn_lookups/new",
    "WY": "https://dws.wyo.gov/dws-division/workforce-center-program-operations/programs/"
    "business-expansion-closing-services/",
}

# Words that mark a page served in place of the one asked for.
CHALLENGES = (
    "incapsula",
    "perfdrive",
    "just a moment",
    "access denied",
    "request blocked",
    "you have been blocked",
    "attention required",
    "request could not be satisfied",
    "requested url was rejected",
    "can not be processed",
    "captcha",
)


def ask(http: httpx.Client, url: str) -> tuple[str, str]:
    """(what came back in a few words, the body) for one request."""
    try:
        res = http.get(url)
    except httpx.HTTPError as error:
        return f"no answer ({type(error).__name__})", ""
    body = res.text if "text" in res.headers.get("content-type", "text") else ""
    low = body.lower()
    # A page served in place of the one asked for is short; a real page may
    # carry a bot manager's script and still be the page.
    short = len(body) < 20000
    mark = next((word for word in CHALLENGES if short and word in low), "")
    title = re.search(r"<title[^>]*>([^<]{0,60})", body, re.IGNORECASE)
    parts = [
        str(res.status_code),
        res.headers.get("content-type", "").split(";")[0],
        f"{len(res.content)} B",
        f"server {res.headers.get('server', '-')}",
    ]
    if res.is_redirect:
        parts.append(f"to {urlsplit(res.headers.get('location', '')).netloc or 'same host'}")
    if mark:
        parts.append(f'says "{mark}"')
    elif title and title.group(1).strip():
        parts.append(f'title "{" ".join(title.group(1).split())}"')
    if "<tr" in low:
        parts.append(f"{low.count('<tr')}+ table rows")
    if ".pdf" in low:
        parts.append("links PDFs")
    return ", ".join(part for part in parts if part), body


def probe(http: httpx.Client, state: str, pages: str | tuple[str, ...]) -> tuple[str, str, str]:
    """(state, what robots.txt gave, what each page gave)."""
    pages = (pages,) if isinstance(pages, str) else pages
    root = "{0.scheme}://{0.netloc}".format(urlsplit(pages[0]))
    robots, body = ask(http, f"{root}/robots.txt")
    allowed = True
    if robots.startswith("200") and "user-agent" in body.lower():
        rules = robotparser.RobotFileParser()
        rules.parse(body.splitlines())
        allowed = all(rules.can_fetch(fetch.USER_AGENT, page) for page in pages)
        delay = rules.crawl_delay(fetch.USER_AGENT)
        robots += f", allows the page: {'yes' if allowed else 'NO'}"
        if delay:
            robots += f", crawl delay {delay}"
        ai = re.findall(r"(?im)^content-signal:.*$|^user-agent:\s*(?:claudebot|gptbot).*$", body)
        if ai:
            robots += ", AI clauses"
    if not allowed:
        return state, robots, "not asked: robots.txt disallows it"
    answers = []
    for page in pages:
        time.sleep(PAUSE)
        answer, _ = ask(http, page)
        path = urlsplit(page).path or "/"
        answers.append(answer if len(pages) == 1 else f"`{path[-40:]}`: {answer}")
    return state, robots, "<br>".join(answers)


def main(wanted: list[str]) -> int:
    unknown = sorted(set(wanted) - set(TARGETS))
    if unknown:
        print(f"No target for: {', '.join(unknown)} (have: {', '.join(TARGETS)})")
        return 2
    lines = ["| State | robots.txt | WARN page |", "|---|---|---|"]
    headers = {"User-Agent": fetch.USER_AGENT, "Accept": "text/html, text/plain;q=0.9, */*;q=0.5"}
    with httpx.Client(headers=headers, timeout=TIMEOUT, follow_redirects=False) as http:
        for state in wanted or list(TARGETS):
            row = probe(http, state, TARGETS[state])
            lines.append("| " + " | ".join(row) + " |")
            print(lines[-1], flush=True)
            time.sleep(PAUSE)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as out:
            out.write(f"Asked as `{fetch.USER_AGENT}`\n\n" + "\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main([arg.upper() for arg in sys.argv[1:]]))
