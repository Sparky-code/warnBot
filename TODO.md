# TODO

- **Explore other ways to share the data.** Mastodon posts are one channel;
  look at APIs and other methods that would let people use the notices, for
  example:
  - a public API or downloadable feed (JSON, CSV) of notices, kept as clean,
    deduplicated data rather than EDD's raw report
  - an RSS/Atom feed, which also lets people filter by county or company
  - other networks (such as Bluesky) or an email digest
  - a simple searchable site (such as GitHub Pages built from the state)

- **Analyze layoffdata.com in depth.** The "WARN Database": a national,
  standardized collection of WARN notices running since 2020 (about 86,000
  notices, 1996 to 2026, per its own figures; first look 2026-12-09). Start
  from https://layoffdata.com/blog/ and answer:
  - **California coverage.** It reports about 23,400 California notices from
    2009 on. Where does that history come from (EDD's report only covers the
    current fiscal year), and how soon after EDD publishes does a notice
    appear there? Compare a sample with warnBot's state.
  - **How it gets the data.** The site says notices are "manually pulled" and
    names no method per state. Does it scrape EDD, and has it hit the same
    403 block? Its update cadence is stated three ways (through the month,
    weekly, monthly).
  - **Schema.** Its API fields include effective date, layoff type,
    temporary or permanent, union, region, county and industry. Which of
    these does EDD's report carry that warnBot drops, and which would be
    worth storing or posting?
  - **Cleaning.** It describes no deduplication or company-name matching,
    and its recent-layoffs table shows street addresses in the city field.
    How do its California rows compare with warnBot's notice keys for
    amended and duplicate notices?
  - **Reuse terms.** The API and full CSV need a paid subscription (prices
    not shown); academic access goes through Dewey Data. Read
    /terms-of-service/ and /citations/: may warnBot link to or cite its
    pages, and does anything limit a free feed of the same public records
    (see the item above on sharing the data)?
  - **Overlap.** It offers state and company pages, a recent-layoffs table
    and a monthly newsletter, but no per-notice feed or social account was
    found. Is a timely per-notice channel (Mastodon, RSS) the gap warnBot
    fills, and is other-state coverage worth adding given it already exists
    there?
  - **Law changes.** Its California WARN post says SB 617 has required more
    content in notices since 2026-01-01. Did EDD's report gain columns, and
    does `parse.py` handle them?
  - Pages not yet read: /data/, /california/, /citations/,
    /terms-of-service/.
