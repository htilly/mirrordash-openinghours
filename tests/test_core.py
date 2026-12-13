"""Ported from MMM-OpeningHours' getOpeningState, osm, placesApi and isAlwaysOpen tests. As there, the times are
in UTC; 2019-06-02 was a Sunday, so 2019-06-0X reads easily: 02 Sun, 03 Mon … 08 Sat."""
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from mirrordash_openinghours import core

MOCK = Path(__file__).parent / "mock_data"
DAYNAMES = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]


def legacy(file):
    return core.normalize_place_legacy(json.loads((MOCK / file).read_text())["result"])


def new(file):
    return core.normalize_place_new(json.loads((MOCK / "places_new" / file).read_text()))


def legacy_periods(file):
    return legacy(file)["opening_hours"]["periods"]


def new_periods(file):
    return new(file)["opening_hours"]["periods"]


def at(iso):
    return datetime.fromisoformat(iso).replace(tzinfo=timezone.utc)


def fmt(t):
    return f"{DAYNAMES[core.js_day(t)]} {t:%H:%M}"


def period(od, ot, cd, ct):
    return {"open": {"day": od, "time": ot}, "close": {"day": cd, "time": ct}}


# ── Thursday, Friday and Saturday 22-03 (open_some_days) ──

def test_on_sunday_afternoon_the_next_opening_is_thursday_22():
    s = core.opening_state(legacy_periods("open_some_days.json"), at("2019-06-02T15:00"))
    assert not s["is_open"] and fmt(s["opens"]) == "Thu 22:00" and fmt(s["closes"]) == "Fri 03:00"


def test_thursday_23_is_open_until_friday_03():
    s = core.opening_state(legacy_periods("open_some_days.json"), at("2019-06-06T23:00"))
    assert s["is_open"] and fmt(s["opens"]) == "Thu 22:00" and fmt(s["closes"]) == "Fri 03:00"


def test_sunday_01_is_still_open_from_saturday_night_across_the_week_boundary():
    s = core.opening_state(legacy_periods("open_some_days.json"), at("2019-06-09T01:00"))
    assert s["is_open"] and fmt(s["closes"]) == "Sun 03:00" and s["closes"].date().isoformat() == "2019-06-09"


def test_the_new_api_mock_gives_the_same_answer():
    assert core.opening_state(new_periods("open_some_days.json"), at("2019-06-09T01:00")) == \
        core.opening_state(legacy_periods("open_some_days.json"), at("2019-06-09T01:00"))


# ── Weekdays count from Sunday ──

def test_a_monday_uses_mondays_hours():
    s = core.opening_state(new_periods("closed_mon_sun.json"), at("2019-06-03T12:00"))
    assert not s["is_open"] and f"{s['opens']:%Y-%m-%d %H:%M}" == "2019-06-04 10:00"


def test_saturday_has_saturdays_hours():
    s = core.opening_state(new_periods("closed_mon_sun.json"), at("2019-06-08T15:00"))
    assert s["is_open"] and f"{s['closes']:%Y-%m-%d %H:%M}" == "2019-06-08 16:00"


# ── A lunch break ──

def test_open_in_the_morning_closes_at_12():
    s = core.opening_state(new_periods("lunch_break.json"), at("2019-06-04T10:00"))
    assert s["is_open"] and fmt(s["closes"]) == "Tue 12:00"


def test_closed_over_lunch_opens_again_at_13():
    s = core.opening_state(new_periods("lunch_break.json"), at("2019-06-04T12:30"))
    assert not s["is_open"] and fmt(s["opens"]) == "Tue 13:00"


def test_friday_evening_the_next_opening_is_monday_09():
    s = core.opening_state(new_periods("lunch_break.json"), at("2019-06-07T18:00"))
    assert f"{s['opens']:%Y-%m-%d %H:%M}" == "2019-06-10 09:00"


# ── Edges ──

def test_opening_and_closing_minute_boundaries():
    periods = new_periods("normal.json")
    assert core.opening_state(periods, at("2019-06-04T08:00"))["is_open"]
    assert not core.opening_state(periods, at("2019-06-04T22:00"))["is_open"]


def test_monday_01_is_open_from_sunday_evening():
    s = core.opening_state(new_periods("open_eve_til_night.json"), at("2019-06-03T01:00"))
    assert s["is_open"] and fmt(s["opens"]) == "Sun 20:00"


def test_no_usable_periods_gives_none():
    assert core.opening_state([], at("2019-06-04T10:00")) is None
    assert core.opening_state([{"open": {"day": 0, "time": "0000"}}], at("2019-06-04T10:00")) is None


def test_back_to_back_periods_merge():
    periods = [period(1, "1800", 2, "0000"), period(2, "0000", 2, "0200")]
    s = core.opening_state(periods, at("2019-06-03T23:00"))
    assert s["is_open"] and fmt(s["closes"]) == "Tue 02:00"


# ── Dated periods (holidays) ──

def test_wednesday_evening_before_two_holidays_has_no_known_opening():
    assert core.opening_state(new_periods("holiday_closed.json"), at("2026-12-23T18:00")) == \
        {"is_open": False, "opens": None, "closes": None}


def test_a_dated_tuesday_is_open_until_17():
    s = core.opening_state(new_periods("holiday_closed.json"), at("2026-12-22T10:00"))
    assert s["is_open"] and f"{s['closes']:%Y-%m-%d %H:%M}" == "2026-12-22 17:00"


def test_a_dated_monday_morning_opens_at_09():
    s = core.opening_state(new_periods("holiday_closed.json"), at("2026-12-21T07:00"))
    assert not s["is_open"] and f"{s['opens']:%Y-%m-%d %H:%M}" == "2026-12-21 09:00"


# ── Another time zone ──

TUESDAY = [period(2, "0900", 2, "1700")]


def test_weekly_hours_are_read_in_the_places_own_time():
    s = core.opening_state(TUESDAY, at("2019-06-04T01:00"), 540)  # 10:00 at UTC+9
    assert s["is_open"] and f"{fmt(s['closes'])} {s['closes']:%z}" == "Tue 17:00 +0900"
    assert not core.opening_state(TUESDAY, at("2019-06-04T01:00"))["is_open"]


def test_the_places_weekday_can_differ_from_the_mirrors():
    s = core.opening_state(TUESDAY, at("2019-06-03T23:30"), 540)  # Tue 08:30 there
    assert not s["is_open"] and f"{s['opens']:%Y-%m-%d %H:%M}" == "2019-06-04 09:00"


def test_dated_periods_are_read_in_the_places_own_time():
    dated = [{"open": {"day": 2, "time": "0900", "date": "2019-06-04"},
              "close": {"day": 2, "time": "1700", "date": "2019-06-04"}}]
    now = at("2019-06-04T07:59")  # 16:59 at UTC+9
    s = core.opening_state(dated, now, 540)
    assert s["is_open"] and core.minutes_between(s["closes"], now) == 1


def test_the_mirrors_own_offset_keeps_the_mirrors_zone():
    now = at("2019-06-04T10:00")
    assert core.place_time(now, 0) is now and core.place_time(now, None) is now


# ── Today's hours ──

def span(i):
    return f"{fmt(i['open'])}-{fmt(i['close'])}"


def test_todays_intervals_split_by_a_break():
    periods = [period(2, "0900", 2, "1200"), period(2, "1300", 2, "1800"), period(3, "0900", 3, "1800")]
    assert [span(i) for i in core.todays_intervals(periods, at("2019-06-04T08:00"))] == \
        ["Tue 09:00-Tue 12:00", "Tue 13:00-Tue 18:00"]


def test_last_nights_period_counts_only_while_it_is_open():
    periods = legacy_periods("open_some_days.json")
    assert [span(i) for i in core.todays_intervals(periods, at("2019-06-09T01:00"))] == ["Sat 22:00-Sun 03:00"]
    assert core.todays_intervals(periods, at("2019-06-09T15:00")) == []
    assert core.todays_intervals([], at("2019-06-04T08:00")) is None


def test_the_week_lists_seven_days_and_marks_all_day():
    week = core.week_intervals(core.parse_opening_hours("Mo-Fr 09:00-17:00; Sa 00:00-24:00"), at("2019-06-04T08:00"))
    assert len(week) == 7 and [d["all_day"] for d in week] == [False, False, False, False, True, False, False]
    assert [len(d["intervals"]) for d in week] == [1, 1, 1, 1, 1, 0, 1]


# ── Always open ──

def test_always_open_in_both_apis_and_not_for_a_normal_store():
    assert core.is_always_open(legacy("24hour.json")) and core.is_always_open(new("24hour.json"))
    assert not core.is_always_open(new("normal.json"))
    assert not core.is_always_open(new("no_opening_hours.json")) and not core.is_always_open(None)


# ── Google's answers ──

def test_normalize_new_maps_the_shape_and_matches_legacy():
    place = new("normal.json")
    assert (place["place_id"], place["name"]) == ("normal-id", "Normal store")
    assert place["opening_hours"]["periods"] == legacy("normal.json")["opening_hours"]["periods"]


def test_current_hours_win_and_keep_their_dates_but_24_7_comes_from_regular():
    periods = new_periods("holiday_closed.json")
    assert all("date" in p["open"] for p in periods)
    place = core.normalize_place_new({"id": "x", "regularOpeningHours": {"periods": [{"open": {"day": 0, "hour": 0, "minute": 0}}]},
                                      "currentOpeningHours": {"periods": [{"open": {"day": 1, "hour": 0, "minute": 0}, "close": {"day": 1, "hour": 23, "minute": 59}}]}})
    assert core.is_always_open(place)


def test_regular_hours_when_current_are_missing_and_none_without_hours():
    place = core.normalize_place_new({"id": "x", "regularOpeningHours": {"periods": [
        {"open": {"day": 1, "hour": 9, "minute": 0}, "close": {"day": 1, "hour": 17, "minute": 0}}]}})
    assert place["opening_hours"]["periods"] == [period(1, "0900", 1, "1700")]
    assert new("no_opening_hours.json")["opening_hours"] is None


def test_utc_offsets_of_both_apis():
    assert core.normalize_place_new({"id": "x", "utcOffsetMinutes": 60})["utc_offset_minutes"] == 60
    assert core.normalize_place_legacy({"utc_offset": 120})["utc_offset_minutes"] == 120
    assert core.normalize_place_legacy({"utc_offset": 120, "utc_offset_minutes": 60})["utc_offset_minutes"] == 60


# ── OpenStreetMap's opening_hours ──

def test_a_weekday_range():
    assert core.parse_opening_hours("Mo-Fr 09:00-17:00") == [period(d, "0900", d, "1700") for d in range(1, 6)]


def test_split_hours_several_rules_and_off():
    assert core.parse_opening_hours("Mo,We 09:00-12:00,13:00-17:00; Sa 10:00-14:00; Su off") == [
        period(1, "0900", 1, "1200"), period(1, "1300", 1, "1700"),
        period(3, "0900", 3, "1200"), period(3, "1300", 3, "1700"), period(6, "1000", 6, "1400")]


def test_no_days_means_every_day():
    assert len(core.parse_opening_hours("10:00-20:00")) == 7


def test_after_midnight_ends_the_next_day_also_across_the_week():
    assert core.parse_opening_hours("Fr-Sa 18:00-02:00") == [period(5, "1800", 6, "0200"), period(6, "1800", 0, "0200")]
    assert core.parse_opening_hours("Fr 18:00-26:00") == [period(5, "1800", 6, "0200")]


def test_a_later_rule_replaces_an_earlier_one():
    assert core.parse_opening_hours("Mo-We 09:00-17:00; Tu off; We 10:00-12:00") == [
        period(1, "0900", 1, "1700"), period(3, "1000", 3, "1200")]


def test_day_ranges_wrap_around_the_week():
    assert [p["open"]["day"] for p in core.parse_opening_hours("Sa-Mo 10:00-12:00")] == [0, 1, 6]


def test_a_comma_between_a_time_and_a_day_starts_a_new_rule():
    assert core.parse_opening_hours("Mo 09:00-17:00, Sa 10:00-14:00") == [period(1, "0900", 1, "1700"), period(6, "1000", 6, "1400")]


def test_24_7_is_always_open():
    for value in ("24/7", "Mo-Su 00:00-24:00"):
        assert core.is_always_open({"opening_hours": {"periods": core.parse_opening_hours(value)}})


def test_a_whole_day_and_never_open():
    assert core.parse_opening_hours("Sa") == [period(6, "0000", 0, "0000")]
    assert core.parse_opening_hours("off") == []


def test_holiday_rules_are_skipped():
    weekdays = [period(d, "0900", d, "1700") for d in range(1, 6)]
    assert core.parse_opening_hours("Mo-Fr 09:00-17:00; PH off; SH Tu-Th 10:00-12:00") == weekdays
    assert core.parse_opening_hours('Mo-Fr,PH 09:00-17:00 "by appointment"') == weekdays


@pytest.mark.parametrize("value", ["", "Mo-Fr 09:00+", "Jan-Mar Mo-Fr 09:00-17:00", "Mo-Fr sunrise-sunset",
                                   "week 1-10 Mo 09:00-17:00", "Mo 25:00-26:00", "gibberish", None])
def test_unsupported_values_raise(value):
    with pytest.raises(core.Unsupported):
        core.parse_opening_hours(value)


def test_parsed_hours_work_with_the_logic():
    periods = core.parse_opening_hours("Mo-Fr 09:00-12:00,13:00-17:00")
    assert fmt(core.opening_state(periods, at("2019-06-04T12:30"))["opens"]) == "Tue 13:00"
    assert fmt(core.opening_state(periods, at("2019-06-07T18:00"))["opens"]) == "Mon 09:00"


def test_osm_elements_and_hours_it_cant_read():
    assert core.normalize_osm_element("node/1", {"tags": {"name": "Bakery", "opening_hours": "Sa 10:00-14:00"}}) == {
        "place_id": "osm:node/1", "name": "Bakery", "utc_offset_minutes": None,
        "opening_hours": {"periods": [period(6, "1000", 6, "1400")]}}
    said = []
    place = core.normalize_osm_element("way/2", {"tags": {"opening_hours": "Mo sunrise-sunset"}}, said.append)
    assert place["name"] == "way/2" and place["opening_hours"] is None and "Unsupported" in said[0]
    assert core.normalize_osm_element("way/2", {})["opening_hours"] is None


# ── Words ──

WORDS = {"FEW_SECONDS": "a few seconds", "A_MINUTE": "a minute", "MINUTES": "{n} minutes", "AN_HOUR": "an hour",
         "HOURS": "{n} hours", "A_DAY": "a day", "DAYS": "{n} days"}


@pytest.mark.parametrize("minutes,text", [(0.5, "a few seconds"), (1, "a minute"), (10, "10 minutes"),
                                           (44, "44 minutes"), (50, "an hour"), (150, "3 hours"), (21 * 60, "21 hours"),
                                           (23 * 60, "a day"), (60 * 60, "3 days")])
def test_humanize_reads_like_moment(minutes, text):
    assert core.humanize(minutes, WORDS) == text
