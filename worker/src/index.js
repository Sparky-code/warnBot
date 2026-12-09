// Relay for California's WARN report.
//
// EDD's site refuses requests from GitHub's hosted runners (HTTP 403), so the
// scheduled run asks this Worker instead: GET /report finds the current
// report on the EDD WARN page, downloads it and returns it unchanged.
// It fetches only the two EDD URLs below, so it cannot be used as a general
// proxy. Nothing is stored and there are no secrets.

const WARN_PAGE = "https://edd.ca.gov/en/jobs_and_training/Layoff_Services_WARN";
const FALLBACK_URL = "https://edd.ca.gov/siteassets/files/jobs_and_training/warn/warn_report1.xlsx";
const REPORT_PREFIX = "https://edd.ca.gov/siteassets/files/jobs_and_training/warn/";
const USER_AGENT = "warnBot/0.3 (+https://github.com/Sparky-code/warnBot)";
const REPORT_LINK = /href="([^"]*warn_report[^"]*\.xlsx)"/i;
const XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";

function get(url) {
  return fetch(url, { headers: { "User-Agent": USER_AGENT }, redirect: "follow" });
}

// The current report's URL, read from the EDD WARN page; the last known URL
// when the page cannot be read or links somewhere unexpected.
async function findReportUrl() {
  try {
    const page = await get(WARN_PAGE);
    if (page.ok) {
      const match = REPORT_LINK.exec(await page.text());
      if (match) {
        const url = new URL(match[1], WARN_PAGE).href;
        if (url.startsWith(REPORT_PREFIX)) return { url, page: page.status };
      }
    }
    return { url: FALLBACK_URL, page: page.status };
  } catch {
    return { url: FALLBACK_URL, page: 0 };
  }
}

function fail(status, message, extra) {
  return Response.json({ error: message, ...extra }, { status });
}

export default {
  async fetch(request) {
    const { pathname } = new URL(request.url);
    if (request.method !== "GET" || pathname !== "/report") {
      return fail(404, "only GET /report");
    }

    const { url, page } = await findReportUrl();
    let upstream;
    try {
      upstream = await get(url);
    } catch (err) {
      return fail(502, "could not reach EDD", { url, page, detail: String(err) });
    }
    if (!upstream.ok) {
      return fail(502, "EDD refused the report", { url, page, status: upstream.status });
    }

    const body = await upstream.arrayBuffer();
    const head = new Uint8Array(body.slice(0, 2));
    if (head[0] !== 0x50 || head[1] !== 0x4b) {
      // an .xlsx file is a zip archive, which starts with "PK"
      return fail(502, "EDD did not return a spreadsheet", { url, page, bytes: body.byteLength });
    }
    return new Response(body, {
      headers: {
        "Content-Type": XLSX,
        "Cache-Control": "no-store",
        "X-Report-Url": url,
        "X-Page-Status": String(page),
      },
    });
  },
};
