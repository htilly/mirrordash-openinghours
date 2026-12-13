"""Opening hours: open or closed now, and when that changes. Ported from MMM-OpeningHours (GPL-3.0).

Three sources, mixed freely: Google Places (a key and billing), OpenStreetMap (free, no key) and hours typed
into the settings (no network). The card is drawn every minute; the places are fetched once a day.
"""

import logging
import time
from datetime import datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

from mirrordash_openinghours import core

logger = logging.getLogger("mirrordash.modules.mirrordash_openinghours")

PLACES_NEW_URL = "https://places.googleapis.com/v1/places/"
PLACES_LEGACY_URL = "https://maps.googleapis.com/maps/api/place/details/json"
# The field mask decides what Google bills: the opening hours put every request in Place Details Enterprise,
# and asking for both hours fields costs the same as one. Do not add fields that are not shown.
PLACES_NEW_FIELD_MASK = "id,displayName,utcOffsetMinutes,currentOpeningHours,regularOpeningHours"
PLACES_LEGACY_FIELDS = "name,opening_hours,place_id,utc_offset"
OSM_API_URL = "https://api.openstreetmap.org/api/0.6/"
OSM_HEADERS = {"User-Agent": "mirrordash-openinghours (MirrorDash module)"}  # OSM's policy: say who you are
# After a failed fetch: 1, 5, then every 30 minutes until it works. Each Google retry is billed.
RETRY_DELAYS = [60, 5 * 60, 30 * 60]


def source_of(entry: dict) -> str:
    """google, osm or own; a row whose source was never picked goes by what is filled in."""
    source = entry.get("source")
    if source in ("google", "osm", "own"):
        return source
    if (entry.get("hours") or "").strip():
        return "own"
    return "osm" if (entry.get("osm_id") or "").strip() else "google"


class OpeningHoursModule:
    __test__ = False

    def __init__(self, config):
        # The mirror adds self.render_template, self.translate and self.fetch_json after __init__.
        self.config = config
        self.name = "mirrordash_openinghours"
        self.interval = 60  # "Open", "Closes in 5 minutes": drawn again every minute
        g = config.get("globals", {})
        try:
            self.tz = ZoneInfo(g.get("timezone") or "Europe/Stockholm")
        except (KeyError, ValueError):
            self.tz = ZoneInfo("Europe/Stockholm")
        self.language = (g.get("language") or "en")[:2]
        self.clock = "%I:%M %p" if g.get("time_format") == "12h" else "%H:%M"
        self.entries = [e for e in config.get("places") or [] if isinstance(e, dict)]
        self.api_key = (config.get("google_api_key") or "").strip()
        self.max_age = config["schedule_hours"] * 3600
        self.known: dict[str, dict] = {}  # the last good place per row, shown while a fetch fails
        self.retry: dict[str, tuple[int, float]] = {}  # row -> (failures in a row, not before)
        self.rejected = False

    def word(self, key: str) -> str:
        return self.translate(key, key) if hasattr(self, "translate") else key

    # ── Fetching ──────────────────────────────────────────────────────────────────────────────────────────

    async def load(self, entry: dict, index: int) -> dict:
        """One row as a place in the internal shape; a row that can't be fetched keeps its last good hours, or
        shows its name with N/A."""
        source = source_of(entry)
        name = (entry.get("name") or "").strip()
        if source == "own":
            return self.own_place(entry, index, name)

        key = self.row_key(entry, source, index)
        failures, not_before = self.retry.get(key, (0, 0))
        if time.time() < not_before:  # waiting to try again: no call, so no bill
            return self.fallback(key, name or key)
        if source == "osm":
            osm_id = (entry.get("osm_id") or "").strip()
            if not core.OSM_ID.match(osm_id):
                logger.warning(f'Invalid OpenStreetMap id "{osm_id}". Use e.g. "node/123456".')
                return self.fallback(key, name or osm_id or self.word("NOT_AVAILABLE"))
            data, error = await self.fetch_json(f"{OSM_API_URL}{osm_id}.json", headers=OSM_HEADERS,
                                                max_age=self.max_age)
            elements = data.get("elements") if isinstance(data, dict) else None
            place = core.normalize_osm_element(osm_id, elements[0], logger.warning) if elements else None
        else:
            place, error = await self.load_google((entry.get("place_id") or "").strip())

        if error or place is None:
            self.retry[key] = (failures + 1, time.time() + RETRY_DELAYS[min(failures, len(RETRY_DELAYS) - 1)])
            logger.warning(f"{name or key}: fetching failed ({error or 'no data'}); trying again in "
                           f"{RETRY_DELAYS[min(failures, len(RETRY_DELAYS) - 1)] // 60} min")
        else:
            self.retry.pop(key, None)
        if place is None:
            return self.fallback(key, name or key)
        self.known[key] = place  # with an error, the mirror's saved answer: the last good one
        return {**place, "alias": name or None}

    async def load_google(self, place_id: str):
        if self.config["use_legacy_api"]:
            data, error = await self.fetch_json(PLACES_LEGACY_URL, max_age=self.max_age, params={
                "place_id": place_id, "fields": PLACES_LEGACY_FIELDS, "key": self.api_key, "language": self.language})
            if isinstance(data, dict) and data.get("status") not in (None, "OK"):
                error = error or f"Google: {data.get('status')}"
                self.rejected = self.rejected or data.get("status") == "REQUEST_DENIED"
                return None, error
            result = data.get("result") if isinstance(data, dict) else None
            return (core.normalize_place_legacy(result) if result else None), error
        data, error = await self.fetch_json(
            f"{PLACES_NEW_URL}{quote(place_id, safe='')}", params={"languageCode": self.language},
            headers={"X-Goog-Api-Key": self.api_key, "X-Goog-FieldMask": PLACES_NEW_FIELD_MASK},
            max_age=self.max_age)
        self.rejected = self.rejected or error == "rejected"
        return (core.normalize_place_new(data) if isinstance(data, dict) and data.get("id") else None), error

    def fallback(self, key: str, name: str) -> dict:
        known = self.known.get(key)
        if known:
            return {**known, "alias": name if name != key else None}
        return {"place_id": key, "name": name, "opening_hours": None, "error": True}

    @staticmethod
    def row_key(entry: dict, source: str, index: int) -> str:
        if source == "osm":
            return "osm:" + (entry.get("osm_id") or "").strip()
        return (entry.get("place_id") or "").strip() or f"row:{index}"

    def own_place(self, entry: dict, index: int, name: str) -> dict:
        """Hours typed into the settings, in OpenStreetMap's syntax. Never fails: hours it can't read show N/A."""
        name = name or f"{self.word('PLACE')} {index + 1}"
        periods = None
        try:
            periods = core.parse_opening_hours(entry.get("hours"))
        except core.Unsupported as e:
            logger.warning(f"{name}: {e}")
        return {"place_id": f"own:{index}", "name": name, "utc_offset_minutes": None,
                "opening_hours": None if periods is None else {"periods": periods}}

    # ── Drawing ───────────────────────────────────────────────────────────────────────────────────────────

    async def render(self) -> str:
        if not self.entries:
            return self.message(self.word("NO_PLACES_PROVIDED"))
        if not self.api_key and any(source_of(e) == "google" for e in self.entries):
            return self.message(self.word("NO_API_KEY_PROVIDED"))

        places = [await self.load(entry, i) for i, entry in enumerate(self.entries)]
        if all(p.get("error") for p in places):
            return self.message(self.word("KEY_REJECTED" if self.rejected else "FETCH_FAILED"))

        now = datetime.now(self.tz)
        rows = [self.row(place, now) for place in places]
        if self.config["hide_closed"]:
            rows = [r for r in rows if r["kind"] != "closed"]
        if self.config["sort_open_first"]:
            rank = {"open": 0, "always": 0, "closed": 1, "unknown": 2}
            rows = sorted(rows, key=lambda r: rank[r["kind"]])  # stable: the settings' order within a group
        if not rows:
            return self.message(self.word("ALL_CLOSED"))
        return self.render_template("widget.html", rows=rows, **self.looks())

    def looks(self) -> dict:
        return {"grey": self.config["look"] == "grey", "align": self.config["text_align"],
                "size": self.config["size"]}

    def message(self, text: str) -> str:
        return self.render_template("widget.html", rows=None, message=text, **self.looks())

    def row(self, place: dict, now: datetime) -> dict:
        """Everything the card shows for one place."""
        out = {"name": place.get("alias") or place.get("name") or "", "lines": [], "week": None, "today": None}
        if core.is_always_open(place):
            return {**out, "kind": "always", "status": self.word("ALWAYS_OPEN")}
        periods = (place.get("opening_hours") or {}).get("periods")
        offset = place.get("utc_offset_minutes")
        state = core.opening_state(periods, now, offset) if core.has_periods(place) else None
        if state is None:
            return {**out, "kind": "unknown", "status": self.word("NOT_AVAILABLE")}

        here = core.place_time(now, offset)
        is_open = state["is_open"]
        minutes_left = core.minutes_between(state["closes"], here) if is_open else None
        soon = is_open and self.config["closing_soon_minutes"] > 0 and minutes_left <= self.config["closing_soon_minutes"]
        out["kind"] = "open" if is_open else "closed"
        out["soon"] = soon
        out["status"] = self.word("OPEN" if is_open else "CLOSED")

        until = state["closes"] if is_open else state["opens"]
        if until is not None:
            if self.config["show_time_until"]:
                left = core.humanize(core.minutes_between(until, here), self.words())
                out["lines"].append(self.word("CLOSES_IN" if is_open else "OPENS_IN")
                                    .replace("{timeUntilClosing}", left).replace("{timeUntilOpen}", left))
            else:
                # A close after midnight reads fine without a day; name it only when it is a day or more away
                show_day = not is_open or core.minutes_between(until, here) >= 24 * 60
                out["lines"].append(f"{self.word('CLOSES' if is_open else 'OPENS')} {self.when(until, here, show_day)}")

        if self.config["show_todays_hours"]:
            today = core.todays_intervals(periods, now, offset) or []
            spans = ", ".join(self.span(i) for i in today) or self.word("CLOSED").lower()
            out["today"] = f"{self.word('TODAY')}: {spans}"
        if self.config["show_week"]:
            out["week"] = [{
                "day": self.day_name(d["day"]),
                "hours": self.word("ALL_DAY") if d["all_day"] else
                ", ".join(self.span(i) for i in d["intervals"]) or self.word("CLOSED"),
            } for d in core.week_intervals(periods, now, offset) or []]
        return out

    def words(self) -> dict:
        return {k: self.word(k) for k in ("FEW_SECONDS", "A_MINUTE", "MINUTES", "AN_HOUR", "HOURS", "A_DAY", "DAYS")}

    def clock_of(self, t: datetime) -> str:
        text = t.strftime(self.clock)
        return text.lstrip("0") if self.clock.startswith("%I") else text

    def span(self, interval: dict) -> str:
        return f"{self.clock_of(interval['open'])}–{self.clock_of(interval['close'])}"

    def day_name(self, t: datetime) -> str:
        return self.word(f"DAY_{core.js_day(t)}")

    def when(self, t: datetime, here: datetime, show_day: bool) -> str:
        """"21:00" today, "imorgon 09:00" tomorrow, otherwise "fre 09:00"."""
        clock = self.clock_of(t)
        if not show_day:
            return clock
        days = (t.date() - here.date()).days
        if days == 0:
            return clock
        if days == 1:
            return f"{self.word('TOMORROW')} {clock}"
        return f"{self.day_name(t)} {clock}"
