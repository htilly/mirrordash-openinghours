"""The module against fake Google and OpenStreetMap answers: what the card says, and how often it calls out (each
Google call is billed). Ported from MMM-OpeningHours' frontend and node_helper tests where the case still exists."""
import json
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from jinja2 import Environment, FileSystemLoader

from mirrordash_openinghours import plugin
from mirrordash_openinghours.plugin import OpeningHoursModule

PACKAGE = Path(plugin.__file__).parent
MOCK = Path(__file__).parent / "mock_data"
SCHEMA = json.loads((PACKAGE / "config_schema.json").read_text())
DEFAULTS = {k: p["default"] for k, p in SCHEMA["properties"].items() if "default" in p}
TEMPLATE = Environment(loader=FileSystemLoader(PACKAGE / "templates"), autoescape=True).get_template("widget.html")
STOCKHOLM = ZoneInfo("Europe/Stockholm")


def mock(name):
    return json.loads((MOCK / "places_new" / name).read_text())


class Fake:
    """Google and OSM by URL; a failing one answers with the last good answer, as the mirror's fetch does."""

    def __init__(self, answers=None):
        self.answers = answers or {}
        self.failing: set[str] = set()
        self.saved: dict = {}
        self.calls: list[tuple] = []

    async def fetch_json(self, url, headers=None, params=None, max_age=None):
        self.calls.append((url, headers, params, max_age))
        key = next((k for k in self.answers if url.endswith(k)), None)
        if key is None or key in self.failing:
            return self.saved.get(key), "offline" if key not in ("bad-key",) else "rejected"
        self.saved[key] = self.answers[key]
        return self.answers[key], None


def make(fake=None, language="sv", time_format="24h", **settings):
    fake = fake or Fake()
    module = OpeningHoursModule({**DEFAULTS, "google_api_key": "test-key", **settings,
                                 "globals": {"timezone": "Europe/Stockholm", "language": language,
                                             "time_format": time_format}})
    words = json.loads((PACKAGE / "translations" / f"{language}.json").read_text())
    module.translate = lambda key, default=None: words.get(key, default)
    module.fetch_json = fake.fetch_json
    module.render_template = lambda name, **context: context
    return module


async def at(module, iso, clock=0.0):
    now = datetime.fromisoformat(iso).replace(tzinfo=STOCKHOLM)
    with patch.object(plugin, "datetime") as dt, patch.object(plugin.time, "time", return_value=clock):
        dt.now.return_value = now
        return await module.render()


def html(context):
    return TEMPLATE.render(translations={"title": "Öppettider"}, show_header=False, heading="", **context).split("<style>")[0]


OWN = [{"source": "own", "name": "Bageriet", "hours": "Mo-Fr 07:00-18:00; Sa 08:00-14:00"},
       {"source": "own", "name": "Macken", "hours": "24/7"},
       {"source": "own", "name": "Återvinningen", "hours": "Tu,Th 16:00-19:00; Sa 09:00-13:00"},
       {"source": "own", "name": "Kiosken", "hours": "Mo sunrise-sunset"}]


# ── What the card says ──

@pytest.mark.asyncio
async def test_open_closed_always_open_and_unknown_rows_from_own_hours():
    fake = Fake()
    context = await at(make(fake, places=OWN), "2026-12-15T10:00")  # a Tuesday
    rows = {r["name"]: r for r in context["rows"]}
    assert (rows["Bageriet"]["status"], rows["Bageriet"]["lines"]) == ("Öppet", ["Stänger 18:00"])
    assert (rows["Macken"]["kind"], rows["Macken"]["status"]) == ("always", "Dygnet runt")
    assert (rows["Återvinningen"]["status"], rows["Återvinningen"]["lines"]) == ("Stängt", ["Öppnar 16:00"])
    assert (rows["Kiosken"]["kind"], rows["Kiosken"]["status"]) == ("unknown", "N/A")
    assert fake.calls == [], "own hours need no network"
    page = html(context)
    assert "oh--grey" in page and page.count('class="oh-place') == 4


@pytest.mark.asyncio
async def test_the_next_opening_names_tomorrow_or_the_day():
    rows = (await at(make(places=OWN), "2026-12-15T20:00"))["rows"]
    assert rows[0]["lines"] == ["Öppnar imorgon 07:00"]
    assert rows[2]["lines"] == ["Öppnar tors 16:00"]


@pytest.mark.asyncio
async def test_after_midnight_shows_only_the_time_and_days_away_names_the_day():
    places = [{"source": "own", "name": "Baren", "hours": "Fr 20:00-02:00"},
              {"source": "own", "name": "Stugan", "hours": "Mo 10:00-24:00; Tu 00:00-24:00; We 00:00-12:00"}]
    rows = (await at(make(places=places), "2026-12-18T23:00"))["rows"]  # Friday
    assert rows[0]["lines"] == ["Stänger 02:00"]
    rows = (await at(make(places=places), "2026-12-14T11:00"))["rows"]  # Monday
    assert rows[1]["lines"] == ["Stänger ons 12:00"]


@pytest.mark.asyncio
async def test_time_left_alias_and_12_hour_english():
    places = [{"source": "own", "name": "Bakery", "hours": "Mo-Fr 07:00-18:00"}]
    rows = (await at(make(places=places, language="en", time_format="12h"), "2026-12-15T10:00"))["rows"]
    assert rows[0]["lines"] == ["Closes 6:00 PM"]
    rows = (await at(make(places=places, show_time_until=True), "2026-12-15T15:00"))["rows"]
    assert rows[0]["lines"] == ["Stänger om 3 timmar"]


@pytest.mark.asyncio
async def test_closing_soon_is_marked_only_inside_its_window():
    places = [{"source": "own", "name": "Bageriet", "hours": "Mo-Fr 07:00-18:00"}]
    assert (await at(make(places=places), "2026-12-15T17:45"))["rows"][0]["soon"]
    assert not (await at(make(places=places), "2026-12-15T17:00"))["rows"][0]["soon"]
    assert not (await at(make(places=places, closing_soon_minutes=0), "2026-12-15T17:45"))["rows"][0]["soon"]
    assert "oh-place--soon" in html(await at(make(places=places, look="colour"), "2026-12-15T17:45"))


@pytest.mark.asyncio
async def test_hide_closed_and_open_first_keep_the_settings_order():
    names = lambda c: [r["name"] for r in c["rows"]]
    assert names(await at(make(places=OWN, hide_closed=True), "2026-12-15T10:00")) == ["Bageriet", "Macken", "Kiosken"]
    assert names(await at(make(places=OWN, sort_open_first=True), "2026-12-15T10:00")) == \
        ["Bageriet", "Macken", "Återvinningen", "Kiosken"]
    places = [OWN[2]]
    context = await at(make(places=places, hide_closed=True), "2026-12-15T10:00")
    assert context["rows"] is None and context["message"] == "Allt är stängt"


@pytest.mark.asyncio
async def test_todays_hours_and_the_week():
    places = [{"source": "own", "name": "Bageriet", "hours": "Mo-Fr 07:00-12:00,13:00-18:00; Su 00:00-24:00"}]
    row = (await at(make(places=places, show_todays_hours=True, show_week=True), "2026-12-15T10:00"))["rows"][0]
    assert row["today"] == "Idag: 07:00–12:00, 13:00–18:00"
    assert [d["day"] for d in row["week"]] == ["tis", "ons", "tors", "fre", "lör", "sön", "mån"]
    assert row["week"][4]["hours"] == "Stängt" and row["week"][5]["hours"] == "Öppet hela dagen"
    closed = (await at(make(places=[OWN[2]], show_todays_hours=True), "2026-12-14T10:00"))["rows"][0]
    assert closed["today"] == "Idag: stängt"


@pytest.mark.asyncio
async def test_every_translation_has_the_same_words_as_english():
    english = set(json.loads((PACKAGE / "translations" / "en.json").read_text()))
    for f in (PACKAGE / "translations").glob("*.json"):
        assert set(json.loads(f.read_text())) == english, f.name


# ── Google ──

@pytest.mark.asyncio
async def test_google_places_are_fetched_with_the_key_in_a_header_once_a_day():
    fake = Fake({"normal-id": mock("normal.json"), "lunch-id": mock("lunch_break.json")})
    module = make(fake, places=[{"source": "google", "place_id": "normal-id", "name": "ICA"},
                                {"source": "google", "place_id": "lunch-id"}])
    context = await at(module, "2026-12-15T10:00")
    assert [r["name"] for r in context["rows"]] == ["ICA", "Closed for lunch"]
    url, headers, params, max_age = fake.calls[0]
    assert url == "https://places.googleapis.com/v1/places/normal-id" and params == {"languageCode": "sv"}
    assert headers["X-Goog-Api-Key"] == "test-key" and headers["X-Goog-FieldMask"] == plugin.PLACES_NEW_FIELD_MASK
    assert max_age == 24 * 3600, "the mirror's saved answer covers the day: no call per drawing, nor per restart"


@pytest.mark.asyncio
async def test_the_legacy_api_is_a_choice():
    fake = Fake({"details/json": json.loads((MOCK / "normal.json").read_text())})
    context = await at(make(fake, places=[{"place_id": "x"}], use_legacy_api=True), "2026-12-15T10:00")
    assert context["rows"][0]["kind"] == "open"
    assert fake.calls[0][2]["key"] == "test-key" and fake.calls[0][2]["place_id"] == "x"


@pytest.mark.asyncio
async def test_google_places_need_a_key_but_own_and_osm_do_not():
    context = await at(make(places=[{"place_id": "x"}], google_api_key=""), "2026-12-15T10:00")
    assert context["message"] == "API-nyckel saknas."
    assert (await at(make(places=OWN[:1], google_api_key=""), "2026-12-15T10:00"))["rows"]
    assert (await at(make(places=[]), "2026-12-15T10:00"))["message"] == "Inga platser tillagda."


@pytest.mark.asyncio
async def test_one_failing_place_is_kept_as_a_row_and_the_rest_still_show():
    fake = Fake({"normal-id": mock("normal.json")})
    rows = (await at(make(fake, places=[{"place_id": "normal-id"}, {"place_id": "gone", "name": "Apoteket"}]),
                     "2026-12-15T10:00"))["rows"]
    assert [(r["name"], r["kind"]) for r in rows] == [("Normal store", "open"), ("Apoteket", "unknown")]


@pytest.mark.asyncio
async def test_every_place_failing_says_so_and_a_rejected_key_says_which():
    context = await at(make(places=[{"place_id": "gone"}]), "2026-12-15T10:00")
    assert context["message"] == "Kan inte hämta öppettiderna."
    fake = Fake({"bad-key": {}})
    fake.failing.add("bad-key")
    context = await at(make(fake, places=[{"place_id": "bad-key"}]), "2026-12-15T10:00")
    assert context["message"] == "Google tog inte emot API-nyckeln."


@pytest.mark.asyncio
async def test_a_failing_place_keeps_its_last_hours_and_retries_after_1_5_and_30_minutes():
    fake = Fake({"normal-id": mock("normal.json")})
    module = make(fake, places=[{"place_id": "normal-id", "name": "ICA"}])
    await at(module, "2026-12-15T10:00", clock=0)
    fake.failing.add("normal-id")
    fake.saved.clear()  # not even the mirror's saved answer: only what the module remembers
    calls = []
    for minute in range(0, 75):  # drawn every minute for an hour and a quarter
        context = await at(module, "2026-12-15T10:00", clock=60 + minute * 60)
        assert context["rows"][0]["kind"] == "open" and context["rows"][0]["name"] == "ICA"
        calls.append(len(fake.calls))
    tries = [i for i in range(1, len(calls)) if calls[i] > calls[i - 1]]
    assert tries == [1, 6, 36, 66], "after 1, 5, then every 30 minutes; never once a minute"
    fake.failing.clear()
    await at(module, "2026-12-15T10:00", clock=60 + 96 * 60)
    assert fake.calls[-1][3] == 24 * 3600, "back to normal: the mirror's saved answer keeps the day"
    assert "normal-id" not in module.retry


@pytest.mark.asyncio
async def test_a_place_in_another_time_zone_shows_its_own_times():
    tokyo = {**mock("normal.json"), "id": "tokyo", "utcOffsetMinutes": 540}
    row = (await at(make(Fake({"tokyo": tokyo}), places=[{"place_id": "tokyo"}]), "2026-12-15T10:00"))["rows"][0]
    assert row["kind"] == "open" and row["lines"] == ["Stänger 22:00"]  # 18:00 in Tokyo
    row = (await at(make(Fake({"tokyo": tokyo}), places=[{"place_id": "tokyo"}]), "2026-12-15T15:00"))["rows"][0]
    assert row["kind"] == "closed" and row["lines"] == ["Öppnar imorgon 08:00"]  # 23:00 in Tokyo


# ── OpenStreetMap ──

@pytest.mark.asyncio
async def test_openstreetmap_places_are_fetched_from_osm_with_the_name_as_alias():
    fake = Fake({"node/1.json": {"elements": [{"tags": {"name": "Bakery", "opening_hours": "Mo-Fr 07:00-18:00"}}]}})
    rows = (await at(make(fake, places=[{"source": "osm", "osm_id": "node/1", "name": "Bageriet"}],
                          google_api_key=""), "2026-12-15T10:00"))["rows"]
    assert rows[0]["name"] == "Bageriet" and rows[0]["kind"] == "open"
    url, headers, _, _ = fake.calls[0]
    assert url == "https://api.openstreetmap.org/api/0.6/node/1.json" and "mirrordash" in headers["User-Agent"]


@pytest.mark.asyncio
async def test_a_bad_osm_id_is_never_fetched():
    fake = Fake()
    rows = (await at(make(fake, places=[{"source": "osm", "osm_id": "123", "name": "X"}, OWN[0]]),
                     "2026-12-15T10:00"))["rows"]
    assert fake.calls == [] and rows[0]["kind"] == "unknown"


def test_a_row_without_a_source_goes_by_what_is_filled_in():
    assert plugin.source_of({"hours": "24/7"}) == "own"
    assert plugin.source_of({"osm_id": "node/1"}) == "osm"
    assert plugin.source_of({"place_id": "x"}) == "google"
