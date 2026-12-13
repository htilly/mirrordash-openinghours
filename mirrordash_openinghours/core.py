"""Opening hours, without side effects: is a place open, and when does that change.

Ported from MMM-OpeningHours (OpeningHoursLogic.js, osm.js, placesApi.js, Parsers.js) by Menturan and
contributors, GPL-3.0. moment became datetime; the shapes and the rules are the same.

A place has one internal shape whatever its source (the legacy Place Details result):

    {"place_id": "ChIJ…", "name": "Some store", "utc_offset_minutes": 60 or None,
     "opening_hours": {"periods": [{"open": {"day": 0-6, "time": "HHmm", "date"?: "YYYY-MM-DD"},
                                    "close": {…}}]} or None}

`day` is 0 = Sunday … 6 = Saturday. A period with a `date` (Places API (New) currentOpeningHours) is used
as it is; one without repeats every week. Always count weekdays from Sunday here (js_day), never with
date.weekday(), which starts on Monday.
"""

import math
import re
from datetime import date, datetime, time, timedelta, timezone

MINUTES_PER_DAY = 24 * 60


def js_day(d: date | datetime) -> int:
    """0 = Sunday … 6 = Saturday, as Google and OpenStreetMap count."""
    return (d.weekday() + 1) % 7


def minutes_between(later: datetime, earlier: datetime) -> float:
    """Real minutes, across a daylight saving change too (aware datetimes in one zone subtract as wall time)."""
    return (later.timestamp() - earlier.timestamp()) / 60


# ── The place's own time ──────────────────────────────────────────────────────────────────────────────────

def place_time(now: datetime, utc_offset_minutes) -> datetime:
    """now in the place's own time, or now itself when the place shares the mirror's offset (or it is unknown),
    so the mirror's zone and its daylight saving changes are kept."""
    if not isinstance(utc_offset_minutes, (int, float)) or isinstance(utc_offset_minutes, bool):
        return now
    if utc_offset_minutes == now.utcoffset().total_seconds() / 60:
        return now
    return now.astimezone(timezone(timedelta(minutes=utc_offset_minutes)))


def at(day: date, hhmm: str, tz) -> datetime:
    return datetime.combine(day, time(int(hhmm[:2]), int(hhmm[2:4])), tzinfo=tz)


def build_intervals(periods, now: datetime) -> list[dict]:
    """Every period as concrete {open, close} around now (last week, this week and next), sorted, with
    back-to-back periods merged. now must already be in the place's time (place_time)."""
    week_start = now.date() - timedelta(days=js_day(now))  # Sunday of this week
    intervals = []
    for p in periods or []:
        if not (isinstance(p, dict) and p.get("open") and p.get("close")):
            continue
        if p["open"].get("date") and p["close"].get("date"):
            intervals.append({"open": at(date.fromisoformat(p["open"]["date"]), p["open"]["time"], now.tzinfo),
                              "close": at(date.fromisoformat(p["close"]["date"]), p["close"]["time"], now.tzinfo)})
            continue
        # Three weeks cover periods that span midnight or the Saturday -> Sunday week boundary
        for offset in (-7, 0, 7):
            start = week_start + timedelta(days=offset)
            opens = at(start + timedelta(days=p["open"]["day"]), p["open"]["time"], now.tzinfo)
            closes = at(start + timedelta(days=p["close"]["day"]), p["close"]["time"], now.tzinfo)
            if closes <= opens:
                closes += timedelta(days=7)
            intervals.append({"open": opens, "close": closes})
    intervals.sort(key=lambda i: i["open"].timestamp())

    # 18:00-00:00 then 00:00-02:00 (or a truncated 23:59 close) is one evening: show the real closing time
    merged: list[dict] = []
    for i in intervals:
        last = merged[-1] if merged else None
        if last and minutes_between(i["open"], last["close"]) <= 1:
            if i["close"] > last["close"]:
                last["close"] = i["close"]
        else:
            merged.append(dict(i))
    return merged


def intervals_for(periods, now: datetime, utc_offset_minutes):
    here = place_time(now, utc_offset_minutes)
    return here, build_intervals(periods, here)


def opening_state(periods, now: datetime, utc_offset_minutes=None) -> dict | None:
    """{"is_open", "opens", "closes"}, or None when the periods hold no usable open/close pair.
    Open: opens/closes are the current period's. Closed: the next period's, or None when no opening is known
    (only with dated periods: closed for the rest of the seven days Google returned, holidays)."""
    here, intervals = intervals_for(periods, now, utc_offset_minutes)
    if not intervals:
        return None
    current = next((i for i in intervals if i["open"] <= here < i["close"]), None)
    if current:
        return {"is_open": True, "opens": current["open"], "closes": current["close"]}
    upcoming = next((i for i in intervals if i["open"] > here), None)
    if not upcoming:
        return {"is_open": False, "opens": None, "closes": None}
    return {"is_open": False, "opens": upcoming["open"], "closes": upcoming["close"]}


def todays_intervals(periods, now: datetime, utc_offset_minutes=None) -> list[dict] | None:
    """Today's intervals in the place's time: those that open today, and the current one if it opened earlier
    (a bar still open from last night)."""
    here, intervals = intervals_for(periods, now, utc_offset_minutes)
    if not intervals:
        return None
    day_start = datetime.combine(here.date(), time(), tzinfo=here.tzinfo)
    day_end = day_start + timedelta(days=1)
    return [i for i in intervals
            if day_start <= i["open"] < day_end or (i["open"] < day_start and i["open"] <= here < i["close"])]


def week_intervals(periods, now: datetime, utc_offset_minutes=None) -> list[dict] | None:
    """Today and the six days after it: [{"day", "all_day", "intervals"}]. An interval is listed on the day it
    opens; all_day when the place is open the whole day."""
    here, intervals = intervals_for(periods, now, utc_offset_minutes)
    if not intervals:
        return None
    week = []
    for n in range(7):
        day_start = datetime.combine(here.date() + timedelta(days=n), time(), tzinfo=here.tzinfo)
        day_end = day_start + timedelta(days=1)
        week.append({
            "day": day_start,
            "all_day": any(i["open"] <= day_start and i["close"] >= day_end for i in intervals),
            "intervals": [i for i in intervals if day_start <= i["open"] < day_end],
        })
    return week


# ── The place shape ───────────────────────────────────────────────────────────────────────────────────────

def has_periods(place) -> bool:
    hours = (place or {}).get("opening_hours") or {}
    return isinstance(hours.get("periods"), list) and len(hours["periods"]) > 0


def is_always_open(place) -> bool:
    """Both Google APIs mark 24/7 as one period that opens Sunday 00:00 and never closes."""
    if not has_periods(place):
        return False
    periods = place["opening_hours"]["periods"]
    first = periods[0]
    return len(periods) == 1 and first["open"]["day"] == 0 and first["open"]["time"] == "0000" \
        and first.get("close") is None


# ── Google Places ─────────────────────────────────────────────────────────────────────────────────────────

def _point(point):
    if not point:
        return None
    out = {"day": point.get("day"), "time": f"{point.get('hour') or 0:02d}{point.get('minute') or 0:02d}"}
    d = point.get("date") or {}
    if d.get("year"):
        out["date"] = f"{d['year']}-{d['month']:02d}-{d['day']:02d}"
    return out


def _always_open_new(periods) -> bool:
    p = periods[0]
    return len(periods) == 1 and p.get("close") is None and (p.get("open") or {}).get("day") == 0 \
        and not p["open"].get("hour") and not p["open"].get("minute")


def _offset(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def normalize_place_new(place: dict) -> dict:
    """A Place Details (New) answer in the internal shape. currentOpeningHours covers the next seven days with
    holidays and other special hours, so it wins; regularOpeningHours is the fallback, and also wins when it
    says 24/7, its documented encoding of that."""
    def usable(h):
        return h if isinstance(h, dict) and isinstance(h.get("periods"), list) and h["periods"] else None
    regular, current = usable(place.get("regularOpeningHours")), usable(place.get("currentOpeningHours"))
    hours = regular if regular and _always_open_new(regular["periods"]) else (current or regular)
    name = (place.get("displayName") or {}).get("text") or place.get("id")
    return {
        "place_id": place.get("id"),
        "name": name,
        "utc_offset_minutes": _offset(place.get("utcOffsetMinutes")),
        "opening_hours": None if hours is None else {
            "periods": [{"open": _point(p.get("open")), "close": _point(p.get("close"))} for p in hours["periods"]]},
    }


def normalize_place_legacy(result: dict) -> dict:
    hours = result.get("opening_hours") or {}
    periods = hours.get("periods")
    offset = result.get("utc_offset_minutes", result.get("utc_offset"))
    return {
        "place_id": result.get("place_id"),
        "name": result.get("name"),
        "utc_offset_minutes": _offset(offset),
        "opening_hours": {"periods": periods} if isinstance(periods, list) and periods else None,
    }


# ── OpenStreetMap's opening_hours ─────────────────────────────────────────────────────────────────────────

DAYS = {"su": 0, "mo": 1, "tu": 2, "we": 3, "th": 4, "fr": 5, "sa": 6}
DAY = r"(?:Mo|Tu|We|Th|Fr|Sa|Su|PH|SH)"
DAY_SELECTOR = re.compile(r"^(" + DAY + r"(?:\s*[-,]\s*" + DAY + r")*)(?![a-z])\s*:?\s*(.*)$", re.IGNORECASE)
TIME_RANGE = re.compile(r"^(\d{1,2})[:.h](\d{2})\s*-\s*(\d{1,2})[:.h](\d{2})$")
NEW_RULE = re.compile(r"(\d|off|closed)\s*,\s*(?=" + DAY + r"(?![a-z]))", re.IGNORECASE)


class Unsupported(ValueError):
    def __init__(self, value, part=None):
        super().__init__(f'Unsupported opening_hours "{value}"' + (f' (at "{part}")' if part else ""))


def _parse_days(selector: str) -> tuple[list[int], bool]:
    """'Mo-We,Fr,PH' -> ([1, 2, 3, 5], holiday=True). Ranges may wrap around the week (Sa-Mo)."""
    days: list[int] = []
    holiday = False
    for part in selector.split(","):
        bounds = [d.strip().lower() for d in part.split("-")]
        if any(d in ("ph", "sh") for d in bounds):
            holiday = True
            continue
        if len(bounds) == 1:
            if DAYS[bounds[0]] not in days:
                days.append(DAYS[bounds[0]])
            continue
        day = DAYS[bounds[0]]
        while True:
            if day not in days:
                days.append(day)
            if day == DAYS[bounds[1]]:
                break
            day = (day + 1) % 7
    return days, holiday


def _parse_times(times: str, value: str) -> list[tuple[int, int]]:
    """'09:00-12:00,13:00-17:00' -> [(540, 720), (780, 1020)]. A close at or before the open is the next day."""
    ranges = []
    for part in times.split(","):
        m = TIME_RANGE.match(part.strip())
        if not m:
            raise Unsupported(value, part.strip())
        opens = int(m[1]) * 60 + int(m[2])
        closes = int(m[3]) * 60 + int(m[4])
        if opens >= MINUTES_PER_DAY or closes > 2 * MINUTES_PER_DAY or int(m[2]) > 59 or int(m[4]) > 59:
            raise Unsupported(value, part.strip())
        if closes <= opens:
            closes += MINUTES_PER_DAY
        ranges.append((opens, closes))
    return ranges


def _hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}{minutes % 60:02d}"


def parse_opening_hours(value) -> list[dict]:
    """The weekly part of OpenStreetMap's opening_hours, as periods ([] is "never open"). Rules are separated by
    `;` and a later rule replaces earlier ones for its days. Holiday rules (PH, SH) are skipped: there is no
    holiday calendar here. Anything else it doesn't understand (months, dates, weeks, sunrise) raises
    Unsupported, so a place shows without hours rather than with wrong ones."""
    if not isinstance(value, str) or not value.strip():
        raise Unsupported(value)
    cleaned = re.sub(r'"[^"]*"', "", value).split("||")[0]  # comments, fallback rules
    cleaned = NEW_RULE.sub(r"\1;", cleaned)  # "Mo-Fr 09:00-17:00, Sa 10:00-14:00": a new rule
    week: list[list[tuple[int, int]]] = [[] for _ in range(7)]
    for rule in (r.strip() for r in cleaned.split(";")):
        if not rule:
            continue
        days, rest = list(range(7)), rule
        selector = DAY_SELECTOR.match(rule)
        if selector:
            days, _ = _parse_days(selector[1])
            if not days:  # a rule for holidays only
                continue
            rest = selector[2].strip()
        if re.fullmatch(r"off|closed", rest, re.IGNORECASE):
            ranges = []
        elif rest in ("", "24/7") or re.fullmatch(r"open", rest, re.IGNORECASE):
            ranges = [(0, MINUTES_PER_DAY)]
        else:
            ranges = _parse_times(re.sub(r"\s+open$", "", rest, flags=re.IGNORECASE), value)
        for day in days:
            week[day] = ranges

    if all(r == [(0, MINUTES_PER_DAY)] for r in week):
        return [{"open": {"day": 0, "time": "0000"}}]  # Google's 24/7 (is_always_open)
    periods = []
    for day, ranges in enumerate(week):
        for opens, closes in ranges:
            periods.append({"open": {"day": day, "time": _hhmm(opens)},
                            "close": {"day": (day + closes // MINUTES_PER_DAY) % 7,
                                      "time": _hhmm(closes % MINUTES_PER_DAY)}})
    return periods


OSM_ID = re.compile(r"^(node|way|relation)/\d+$")


def normalize_osm_element(osm_id: str, element, log=lambda message: None) -> dict:
    """An OpenStreetMap element in the internal shape. Hours it can't read give a place without hours."""
    tags = (element or {}).get("tags") or {}
    periods = None
    if tags.get("opening_hours") is not None:
        try:
            periods = parse_opening_hours(tags["opening_hours"])
        except Unsupported as e:
            log(str(e))
    return {"place_id": f"osm:{osm_id}", "name": tags.get("name") or osm_id,
            "utc_offset_minutes": None,  # OpenStreetMap has no time zones: the mirror's is used
            "opening_hours": None if periods is None else {"periods": periods}}


# ── Words ─────────────────────────────────────────────────────────────────────────────────────────────────

def humanize(minutes: float, words: dict) -> str:
    """moment's duration.humanize(): "a few seconds", "an hour", "3 hours", "a day", "5 days"."""
    ms = abs(minutes) * 60_000

    def rounded(unit_ms):
        return math.floor(ms / unit_ms + 0.5)
    seconds, mins, hours, days = rounded(1000), rounded(60_000), rounded(3_600_000), rounded(86_400_000)
    if seconds < 45:
        return words["FEW_SECONDS"]
    if mins <= 1:
        return words["A_MINUTE"]
    if mins < 45:
        return words["MINUTES"].replace("{n}", str(mins))
    if hours <= 1:
        return words["AN_HOUR"]
    if hours < 22:
        return words["HOURS"].replace("{n}", str(hours))
    if days <= 1:
        return words["A_DAY"]
    return words["DAYS"].replace("{n}", str(days))
