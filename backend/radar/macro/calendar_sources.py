"""Read publication dates from agency schedules."""
from datetime import datetime, time, timedelta, timezone
from html.parser import HTMLParser
import re

from radar.core.market_sessions import NY_TZ
from .release_calendar import CancelledRelease, Release

BLS_CPI = "https://www.bls.gov/schedule/news_release/cpi.htm"
BLS_EMPLOYMENT = "https://www.bls.gov/schedule/news_release/empsit.htm"
BLS_TEXT_READER = "https://r.jina.ai/"
BEA = "https://www.bea.gov/news/schedule/ics/online-calendar-subscription.ics"
FED = "https://www.federalreserve.gov/releases/g17/release_dates.htm"


class TableRows(HTMLParser):
    """Extract normalized text from table rows, including nested markup."""

    def __init__(self, html):
        super().__init__()
        self.rows = []
        self.row = None
        self.cell = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row = []
        elif tag in ("th", "td") and self.row is not None:
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ("th", "td") and self.cell is not None and self.row is not None:
            self.row.append(" ".join(" ".join(self.cell).split()))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = self.cell = None


def _month(text):
    name, year = text.replace(".", "").split()
    fmt = "%b %Y" if len(name) <= 3 else "%B %Y"
    return datetime.strptime(f"{name} {year}", fmt).date()


def _dated(text):
    clean = text.replace(".", "")
    for fmt in ("%B %d, %Y %I:%M %p", "%b %d, %Y %I:%M %p"):
        try:
            return datetime.strptime(clean, fmt).replace(tzinfo=NY_TZ)
        except ValueError:
            continue
    raise ValueError(f"Invalid agency release timestamp: {text!r}")


def bls(html):
    rows = TableRows(html).rows
    return _bls_rows(rows)


def bls_text(markdown, official_url):
    """Read the release table from a public text rendering of the BLS page."""
    if f"URL Source: {official_url}" not in markdown.splitlines():
        raise ValueError("BLS text rendering has an unexpected source")
    rows = []
    for line in markdown.splitlines():
        if line.startswith("|") and line.endswith("|"):
            cells = [cell.strip() for cell in line[1:-1].split("|")]
            if not all(re.fullmatch(r":?-+:?", cell) for cell in cells):
                rows.append(cells)
        elif rows:
            rows.append([])
    return _bls_rows(rows)


def _bls_rows(rows):
    start = next((i for i, row in enumerate(rows) if row == ["Reference Month", "Release Date", "Release Time"]), None)
    if start is None:
        raise ValueError("BLS schedule table missing")
    releases = []
    for row in rows[start + 1:]:
        if len(row) not in (2, 3):
            break
        period, day = row[:2]
        if not re.fullmatch(r"[A-Za-z]+\.? \d{4}", period):
            continue
        reference = _month(period)
        if re.fullmatch(r"(?:cancelled|canceled|will not be published|not published)\.?",
                        day, re.IGNORECASE):
            releases.append(CancelledRelease(reference))
        elif len(row) == 3:
            releases.append(Release(reference, _dated(f"{day} {row[2]}")))
        else:
            raise ValueError("BLS release time missing")
    return releases


def bea(ics):
    if not ics.startswith("BEGIN:VCALENDAR") or not ics.rstrip().endswith("END:VCALENDAR"):
        raise ValueError("Invalid BEA calendar")
    unfolded = re.sub(r"\r?\n[ \t]", "", ics)
    releases = []
    for block in re.findall(r"BEGIN:VEVENT\r?\n(.*?)END:VEVENT", unfolded, re.S):
        fields = {}
        for line in block.splitlines():
            field, _, value = line.partition(":")
            fields[field.split(";")[0]] = value
        title = fields.get("SUMMARY", "").replace(r"\,", ",")
        match = re.fullmatch(r"Personal Income and Outlays, ([A-Za-z]+ \d{4})", title)
        if not match:
            continue
        if fields.get("STATUS") == "CANCELLED":
            releases.append(CancelledRelease(_month(match[1])))
            continue
        utc = datetime.strptime(fields.get("DTSTART", ""), "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        releases.append(Release(_month(match[1]), utc.astimezone(NY_TZ)))
    return releases


def fed(html):
    releases = []
    for label, value in re.findall(r"^([A-Z][a-z]+ \d{4})[ \t]+(\d{2}-[A-Za-z]+-\d{4})\s*$", html, re.M):
        day = datetime.strptime(value, "%d-%B-%Y").date()
        if day.replace(day=1) != _month(label):
            raise ValueError("G.17 release month mismatch")
        period = (day.replace(day=1) - timedelta(days=1)).replace(day=1)
        releases.append(Release(period, datetime.combine(day, time(9, 15), NY_TZ)))
    return releases
