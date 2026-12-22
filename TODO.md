# TODO

The goal: make WARN data actionable and extend it from California to the
whole US, improving on what aggregators such as layoffdata.com offer and
enriching each notice with other public data.

Every source is a government one, read directly (state WARN agencies, SEC,
BLS and so on). Aggregator sites are a reference for comparison only: never
a feed, a backfill or a dependency.

## 1. Ingest the whole US into one schema, largest states first

One adapter per state behind a common notice schema (`src/warnbot/sources/`),
each reading the state agency's own publication.

- **Improve on the aggregators.** Keep both the notice date and the date the
  agency processed it, split the city from the address, and group filings
  that list several sites.
- **Starting point.** [warn-scraper](https://github.com/biglocalnews/warn-scraper)
  (Big Local News, Apache-2.0) has scrapers for 44 jurisdictions that read
  the agencies directly. Decide per state whether to depend on it, port its
  scraper or write one. It has none for Minnesota, Nevada, New Hampshire,
  North Carolina, West Virginia or Puerto Rico.
- **Order.** Thirty-seven jurisdictions are in the scheduled run: Alabama,
  Alaska, Arizona, California, Delaware, the District of Columbia,
  Florida, Georgia, Hawaii, Idaho, Illinois, Indiana, Iowa, Kansas, Kentucky,
  Maine, Maryland, Massachusetts, Mississippi, Montana, Nebraska, New
  Jersey, New York, North Carolina, North Dakota, Ohio, Oregon,
  Pennsylvania, Rhode Island, South Carolina, South Dakota, Texas, Utah,
  Vermont, Virginia, Washington and Wisconsin. None is posted notice by
  notice. North Dakota, Idaho, South Carolina and Mississippi publish
  only PDFs, read with `sources/_pdf.py`.
- **Asked from a runner, 2026-12-22** (the "Probe state sites" workflow,
  one request each, warnBot's user agent), for the states still missing:
  - *Refused*: Colorado (CloudFront 403), Michigan (Akamai 403), New
    Mexico (403, "requested URL was rejected"), Nevada (403), Tennessee
    (AWS load balancer 403), Missouri (an Incapsula challenge).
  - *No answer*: Connecticut (connection timed out).
  - *Barred by robots.txt*: Louisiana (laworks.net disallows the page).
  - *Server error*: Wyoming (504 from its host, twice).
  - *Still offline*: Mississippi ("Important Update" page).
  - *Answers*: Hawaii (built), West Virginia, Minnesota (see below).
    West Virginia's WARN listing (workforcewv.org) is a link per notice,
    named by hand ("Marfork Coal Company WARN 12-1-26", "Greenbrier
    Minerals July WARN"), each a PDF letter: the company and a date at
    best, no count unless the letters are read.
  - *Empty without scripts*: Oklahoma (its list moved to
    employoklahoma.gov, a Salesforce site).
  - *Publishes no list*: Arkansas, New Hampshire (from the 2026-12-12
    survey).
- **Minnesota.** Answers a runner, but its bot manager challenged a
  repeat request within seconds, its archive lists company and date only
  (the counts are in a PDF per notice), and its monthly report PDFs mix in
  layoffs found in the news. Left out for now.
- **Building from a runner.** Most states left refuse the owner's machine
  (it is outside the US) and answer GitHub's runners. The "Probe state
  sites" workflow asks them from a runner, and with `urls` saves copies of
  pages as an artifact (`ops/samples.py`) to build a source from.
- **Not in yet: five states refused warnBot from the owner's machine.**
  Tried on 2026-12-12 through a VPN and again without it, with the same
  answers. Both addresses are outside the United States (the machine is
  in UTC+7 and is answered from Singapore), and many state sites turn
  away foreign addresses, so this says little about the bot: the
  scheduled run leaves from GitHub's runners in the US. Probe from a
  runner before deciding anything about these. None publishes the list
  on another official host that we found.

  | State | Agency's WARN page | robots.txt | The page | In front of the site |
  |---|---|---|---|---|
  | Michigan | `www.michigan.gov/leo/bureaus-agencies/wd/data-public-notices/warn-notices` | 403 | 403 | Akamai |
  | Tennessee | `www.tn.gov/workforce/general-resources/major-publications0/major-publications-redirect/reports.html` | 403 | 403 | AWS load balancer |
  | Colorado | `cdle.colorado.gov/employers/layoff-separations/layoff-warn-list` | 403 | 403 | CloudFront |
  | Missouri | `jobs.mo.gov/warn` (a page per year: `/warn/2026`) | challenge | challenge | Imperva Incapsula |
  | Minnesota | `mn.gov/deed/business/layoff-resources/warn-archive/` | 200 | challenge | Radware bot manager |

  Minnesota's lists are a PDF per notice and a list PDF per month, and its
  robots.txt sets visiting hours of 00:00 to 12:00 GMT. Colorado has at
  times shown its list through an embedded Google Sheet (not confirmed:
  the page could not be read).
- **The other thirty, surveyed 2026-12-12** (the 28 remaining states, DC
  and Puerto Rico), each asked once from the owner's machine. "Refused"
  therefore means refused from abroad; `ops/probe.py` asks again from a
  runner.

  | Result | States |
  |---|---|
  | Built since | Alabama, Alaska, DC, Hawaii, Iowa, Montana, South Dakota |
  | Open, a PDF list | North Dakota (one file, 2015 on), South Carolina (one per year, renamed at each update) |
  | Open, a link per notice | Hawaii (a page or PDF per notice; no counts in the list), West Virginia (a PDF per notice) |
  | Open, but empty without scripts | Oklahoma (a Salesforce site: the list comes from its internal call) |
  | Open, out of date | Puerto Rico (workbooks for 2019 to 2021 only) |
  | A JobLink job site (as Arizona) | Kansas, Maine, Delaware (refused); Vermont (not asked) |
  | Refused or no answer | Connecticut (the list's host, with a 200 status), Idaho, Kentucky, Louisiana, Mississippi, Nebraska, Nevada, New Mexico, Oregon, Rhode Island, Utah, Wyoming |
  | Does not publish | Arkansas (cites A.C.A. § 11-10-314), New Hampshire (no list found) |

  By search results only, not seen: PDF lists in Idaho, Mississippi (per
  quarter), Nevada and New Mexico (per year); a workbook in Rhode Island;
  the site's own paged list in Oregon; a table in Utah and Nebraska. Iowa
  also embeds a Tableau Public dashboard, which is not read.
- **Patterns so far.** How a state can be read falls into a few kinds;
  build for the kind, not the state:
  1. *A table in the page* (plain HTML): MD, NC, IN, VA, WI, PA. Read with
     `sources/_table.py`; a year per page is common.
  2. *A file at a known or linked address* (CSV, workbook): OH, NJ, MA, CA.
  3. *The site's own search or data endpoint* (JSON, paged HTML, form
     posts): TX, IL, FL, GA, WA, AZ. Costs more requests; filter by date.
  4. *A third party's dashboard or sheet embedded in the page*: NY
     (Tableau Public, allowed by name), CO (Google Sheet, unconfirmed).
     Each needs the owner's decision.
  5. *PDF only*: a list per month or year (MN, NC before 2026), or a PDF
     per notice. Needs a PDF reader; a PDF per notice is out of scope.
  7. *A link per notice* (HI, WV; AZ and GA for the counts): the list
     gives a name and a date, the rest is on a page or PDF per notice.
     Wants a step that fetches the detail for notices not seen before.
  8. *A shared product*: the JobLink search at `/search/warn_lookups`
     (AZ, KS, ME, DE, VT). One source should serve them all.
  9. *Empty without scripts* (OK): set aside.
  6. *The site refused the request* (the table above). First find out
     whether a US runner is refused too. If it is: a file on another
     state host, asking the agency, or the owner's decision on a relay.
  Also recurring: robots.txt that bars AI crawlers but not ordinary bots
  (MD, VA, WI), updates listed as further records (MA, WI, MD), counts
  only on a page per notice (AZ, GA), and a month where a day should be
  (PA, NJ).
- **Backfill.** A window of about a year is the base for now. Illinois,
  Washington, Maryland and North Carolina are read back to 1 January of
  the year before (North Carolina only from 2026: earlier years are PDF
  reports); California, Florida, Georgia, Ohio, New York and Pennsylvania
  hold what their agencies currently list. Build a longer history later,
  as a one-off load per state rather than in the daily run.
- **AI and robots.txt.** Maryland's robots.txt says `ai-input=no` and
  Virginia's bars AI crawlers by name; both allow ordinary bots. The
  owner's ruling: collect with warnBot's ordinary fetch, and analysing the
  collected data locally with AI is fine. Don't point AI browsing tools at
  those sites.
- **Per-state gaps.**
  - *Counts.* The job-site states (Arizona, Kansas, Maine, Vermont,
    Delaware) list none; each new notice's own page is read once for it
    (`Source.details`). Notices recorded before that have none. Hawaii's
    notices since August 2026 have a page each, read the same way, its
    first run included (`details_first`); its notices before then are PDF
    letters, never read, so they have no count. West Virginia could use
    the same step only by reading its letters.
  - *Updates, amendments and rescissions* (every state checked 2026-12-22).
    `company.group` counts a restated site once at its latest figure, adds
    one marked as additional workers, and drops a rescinded notice; the
    store stops counting rows a notice corrected in place no longer lists
    (`rows.gone`). How each state shows a change:
    - Marked in the type: Massachusetts ("Updated"), Wisconsin ("Update 1:
      ..."), Iowa ("Amendment - ..."; "Additional Employees" adds), DC
      ("(amended)"), Maryland ("(rescinded)").
    - Marked in the name: Ohio ("UPDATE Acme"), Pennsylvania ("(UPDATED)",
      once in the address), Texas ("Acme Updated"), Rhode Island ("(updated
      from previous)", with "(additional)" by the number, which adds); New
      York, Maryland and Virginia mark a rescission there.
    - Corrected in place, so the notice comes back with other rows: Illinois,
      Indiana, Utah ("645 Revised"), Idaho, Maryland, Alaska, South Dakota,
      New Jersey, Kentucky, New York, and the job-site states (Arizona,
      Kansas, Maine, Vermont, Delaware).
    - Nothing marked; a later filing is a notice of its own: California,
      Alabama, Florida, Georgia, Montana, Nebraska, North Carolina, North
      Dakota, Oregon, South Carolina, Mississippi, Washington. A company's
      second notice at one place there adds, which is right for a further
      round of layoffs and wrong for an unmarked restatement; nothing in
      their lists tells the two apart.
  - *Thin lists.* Georgia has only company, date and employees (the rest is
    on a page per notice). DC and South Dakota have no city or type;
    Montana no city; Florida and New Jersey no county. Pennsylvania and New
    Jersey give the month, not the day (`date_precision`). Oregon and
    Mississippi list layoffs below the WARN threshold too, labelled.
  - *Addresses to watch.* Ohio's file holds the current year only and its
    address is built from the year (jfs.ohio.gov itself answers warnBot
    with 404): confirm it each January.
  - *New York* is read from the Department of Labor's Tableau Public
    dashboard, the one allowed exception to government-hosted sources.
- **Texas.** Read from the Workforce Commission's dataset on
  data.texas.gov, because twc.texas.gov answers automated requests with a
  browser challenge. The scheduled run keeps its full history (2,400
  notices from 2019 on), which took the state from about 0.5 MB to 2 MB.
- **Access.** Check each agency's site before building its adapter. EDD
  answers automated requests with 403, which is why California goes through
  the relay in `worker/`.
- **Posting.** A new state is ingested only. Posting it needs its own tags
  (the post text says `#California` today) and the owner's go-ahead.
- **Also.** Log any report header an adapter does not recognise: a new
  column is dropped silently today, and California's SB 617 (in effect since
  2026-01-01) may have added some.
- **Done when** those five states load daily into the same tables, each with
  a fixture-based test.

## 2. Resolve each filer to a real entity and attach outside data

Map the name as filed ("Archer Aviation Inc. (190 W. Tasman Drive)") to a
canonical company, its parent and, where public, an SEC identifier.

- **Public pulse, private enrichment (owner's decision 2026-12-12).** This
  site stays a free weekly pulse: notices as filed, grouped, counted and in
  feeds. The link from an employer to its listed parent, SEC identifier and
  filings is built in the private `layoffsignal` repo and is not published
  here; the items below that attach company data describe that private
  layer.

- **Grouping (started).** `company.py` gives the names one employer files
  under a shared key and groups rows by company, so 62 PG&E notices in one
  week are one item. Nothing is dropped for being hard to identify: a name
  the rules cannot simplify is its own company, and the name as filed is
  always kept. Next: store the key, and fill `ALIASES` (subsidiaries,
  parents, renamings) from SEC data instead of by hand.

- **SEC EDGAR.** Link each notice to any 8-K filed within about 30 days,
  especially Item 2.05 (exit and restructuring costs), and take reported
  headcount from the 10-K, so a layoff can be shown as a share of the
  company.
- **Labour-market context.** BLS county unemployment and industry
  employment, joined by county and NAICS sector, to show how large a layoff
  is for the local sector.
- **Other candidates.** USAspending for federal contractors; Department of
  Labor H-1B filings for employers laying off while sponsoring visas.
- **State size.** The state branch is public and must stay small. Decide
  where enrichment tables live before adding them.
- **Done when** every notice carries an entity ID, and public-company
  notices carry a filing link and a share-of-workforce figure.

## 3. Publish it so people can act on it

- **Free feed and files.** Atom plus JSON or CSV, filterable by state,
  county, company and sector, for example on GitHub Pages built from the
  state.
- **Derived signals.** Notices with less than 60 days between the notice and
  effective dates, repeat filers, a countdown to the effective date, and
  layoffs that are large for the county.
- **Daily site and feed (built).** `warnbot site` writes the page, Atom
  feeds (all states and one per state) and JSON/CSV; the scheduled run
  publishes it to GitHub Pages. The page leads with the week: total
  employees, companies and states, the ten largest layoffs and a table by
  state, from the same notices as the weekly post.
- **Weekly post (live).** The scheduled run posts the ten largest layoffs
  of the last complete week across all states, grouped by company within a
  state, with a link to the site. It replaced California's per-notice
  posts on 2026-12-11. Still to do: the account's intro and profile still
  describe one post per California notice.
- **Map (live).** States shaded white to purple by employees affected,
  drawn as SVG when the site is built (`usmap.py`, outlines from us-atlas
  via `ops/us_states.py`). Periods: the week the page leads with (default),
  this month, six months and the year so far, never before 1 January.
  States warnBot does not read, or has no notices from yet, are hatched.
  The weekly post carries the week's map as a picture (`mapimage.py`,
  drawn with Pillow in the light theme, alt text with every state's
  figures); a run keeps it as the `weekly-map` artifact, so a dry run
  shows what would be posted. If it cannot be drawn or uploaded, the post
  goes out without it. Still to do:
  - *Year picker*: choose a past year once the history reaches back
    (see Backfill).
  - *County and city detail*: circles per county or city from the Census
    Bureau's Gazetteer files (county and place centroids), matched on the
    county or city each row has; no geocoding service. New Jersey has
    cities only and Maryland neither: fall back to the workforce area or
    the state.
  - *Shared tokens*: the purple steps (`usmap.LIGHT` and `usmap.DARK`) belong in the templates repo's `tokens.css` as a sequential
    ramp, light and dark.
- **Other channels.** Other networks (such as Bluesky) or an email digest.
- **Done when** the feed is live from the state, and an entry shows the
  company share, the local context and any short-notice flag.
