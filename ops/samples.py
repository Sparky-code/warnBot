"""Save copies of state agency pages, fetched from here, for building a source.

Several state sites refuse requests from the owner's machine but answer
GitHub's runners, so a source for them is built from copies fetched on a
runner. This fetches each address once with warnBot's own user agent, after
reading the host's robots.txt and skipping any address it disallows, two
seconds apart (or the host's crawl delay), and saves the bodies with their
status and headers. Run by the "Probe state sites" workflow with `urls`:

    uv run python ops/samples.py samples URL [URL ...]

A refusal is saved as it came; nothing is retried or worked around.
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from urllib import robotparser
from urllib.parse import urlsplit

import httpx

from warnbot import fetch

PAUSE = 2.0
TIMEOUT = 60
LIMIT = 40  # addresses a run


def _name(index: int, url: str) -> str:
    parts = urlsplit(url)
    slug = re.sub(r"[^A-Za-z0-9.]+", "-", f"{parts.netloc}{parts.path}?{parts.query}").strip("-")
    return f"{index:02d}-{slug[:120]}"


def main(out: Path, urls: list[str]) -> int:
    if len(urls) > LIMIT:
        print(f"At most {LIMIT} addresses a run")
        return 2
    out.mkdir(parents=True, exist_ok=True)
    rules: dict[str, robotparser.RobotFileParser | None] = {}
    headers = {"User-Agent": fetch.USER_AGENT, "Accept": "text/html, text/plain;q=0.9, */*;q=0.5"}
    with httpx.Client(headers=headers, timeout=TIMEOUT, follow_redirects=True) as http:
        for index, url in enumerate(urls, 1):
            root = "{0.scheme}://{0.netloc}".format(urlsplit(url))
            if root not in rules:
                try:
                    res = http.get(f"{root}/robots.txt")
                    parser = robotparser.RobotFileParser()
                    parser.parse(res.text.splitlines() if res.status_code == 200 else [])
                    rules[root] = parser
                except httpx.HTTPError:
                    rules[root] = None
                time.sleep(PAUSE)
            parser = rules[root]
            if parser is not None and not parser.can_fetch(fetch.USER_AGENT, url):
                print(f"{index:02d} skipped, robots.txt disallows: {url}")
                continue
            delay = (parser.crawl_delay(fetch.USER_AGENT) if parser else None) or PAUSE
            name = _name(index, url)
            try:
                res = http.get(url)
            except httpx.HTTPError as error:
                print(f"{index:02d} no answer ({type(error).__name__}): {url}")
                time.sleep(float(delay))
                continue
            (out / f"{name}.body").write_bytes(res.content)
            meta = {
                "url": url,
                "final": str(res.url),
                "status": res.status_code,
                "headers": dict(res.headers),
            }
            (out / f"{name}.json").write_text(json.dumps(meta, indent=2))
            kind = res.headers.get("content-type", "").split(";")[0]
            print(f"{index:02d} {res.status_code} {kind} {len(res.content)} B: {url}", flush=True)
            time.sleep(float(delay))
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), sys.argv[2:]))
