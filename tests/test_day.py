"""What happens in the course of a day."""

import asyncio
from datetime import timedelta

import pytest
from conftest import App, Home, buttons
from homeassistant.components.calendar import CalendarEvent
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

from custom_components.kleiderschrank import readings, wardrobe


async def test_a_whole_day(home: Home, app: App) -> None:
    entry = await home.connect("anna")
    await home.pass_time("06:29")
    assert app.calls == []

    await home.pass_time("06:30")
    assert app.paths("anna") == ["context"]
    assert app.pushed == []
    app.clear()

    # At this minute both are due, and the context is sent once and first.
    await home.pass_time("07:00")
    assert app.paths("anna") == ["context", "suggestion"]
    [(phone, morning)] = app.pushed
    assert phone == "anna"
    assert (morning["title"], morning["message"]) == (
        "2 bis 7 Grad, trocken",
        "Pullover, Jeans.",
    )
    assert morning["data"]["tag"] == "kleiderschrank-vorschlag"
    assert morning["data"]["url"] == app.origin
    assert morning["data"]["image"] == f"{app.origin}/api/outfit-image/abc"
    assert list(buttons(morning)) == ["Zieh ich an", "Was anderes"]
    app.clear()

    tapped = buttons(morning)["Was anderes"]
    await home.tap("anna", tapped)
    [body] = app.bodies("answer")
    assert body == {
        "key": "_".join(tapped.split("_")[:3]),
        "suggestionId": tapped.rsplit("_", 1)[1],
        "action": "next",
    }
    [(_, other)] = app.pushed
    assert other["message"] == "Hemd, Jeans."
    assert other["data"]["tag"] == morning["data"]["tag"]
    app.clear()

    await home.tap("anna", buttons(other)["Zieh ich an"])
    assert app.bodies("answer")[0]["action"] == "wear"
    [(_, worn)] = app.pushed
    assert (worn["message"], buttons(worn)) == ("Eingetragen.", {})
    app.clear()

    await home.set_state("sensor.waschmaschine", "finished")
    [(_, question)] = app.pushed
    assert (question["title"], question["message"]) == (
        "Waschmaschine fertig",
        "War das der Wäschekorb?",
    )
    assert question["data"]["tag"] == "kleiderschrank-waesche"
    app.clear()
    await home.tap("anna", buttons(question)["Ja"])
    [body] = app.bodies("washer")
    assert body == {"key": body["key"], "wash": app.wash, "confirm": True}
    assert body["key"].startswith("KS_YES_")
    [(_, done)] = app.pushed
    assert (done["title"], done["message"], buttons(done)) == (
        "Wäsche",
        "2 Teile trocknen jetzt.",
        {},
    )
    app.clear()

    await home.tap("anna", buttons(question)["Nein"])
    assert app.bodies("washer")[0]["confirm"] is False
    assert app.pushed == []
    app.clear()

    await home.pass_time("06:59")
    assert set(app.paths("anna")) == {"context"}
    assert len(app.calls) == 47
    assert entry.state.name == "LOADED"


async def test_message_with_weather_and_appointments(home: Home, app: App) -> None:
    await home.connect("anna", calendars=["calendar.anna", "calendar.arbeit"])
    await home.pass_time("06:30")
    [body] = app.bodies("context")
    assert body["key"] == f"lage-{int(home.now.timestamp() * 1000)}"
    weather = body["weather"]
    assert weather["unit"] == "C"
    assert len(weather["hours"]) == 48
    assert weather["hours"][0] == {
        "at": "2026-12-23T00:00:00+01:00",
        "temp": 2.5,
        "rainChance": 40,
        "rain": 0.12,
    }
    assert weather["days"] == [
        {"day": day, "min": 2, "max": 7, "rainChance": 40}
        for day in ("2026-12-23", "2026-12-24")
    ]
    assert [event["allDay"] for event in body["events"]] == [True, True, False, False]
    assert body["events"][0] == {
        "start": "2026-12-23",
        "end": "2026-12-24",
        "allDay": True,
        "title": "x" * 200,
    }
    assert body["events"][2]["start"] == "2026-12-23T10:00:00+01:00"
    asked = home.calendars["anna"].asked
    assert [at.isoformat() for at in asked] == [
        "2026-12-23T00:00:00+01:00",
        "2026-12-30T00:00:00+01:00",
    ]


async def test_values_the_app_would_refuse_are_left_out(
    home: Home, app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    forecast = [
        {
            "datetime": "2026-12-23T08:00:00+00:00",
            "native_temperature": 3,
            "precipitation_probability": 140,
        },
        {"datetime": "2026-12-23T09:00:00+00:00", "native_temperature": None},
        {
            "datetime": "2026-12-23T10:00:00+00:00",
            "native_temperature": 4,
            "native_precipitation": -1,
        },
    ]

    async def hourly() -> list[dict]:
        return forecast

    monkeypatch.setattr(home.weather, "async_forecast_hourly", hourly)
    await home.connect("anna")
    await home.pass_time("06:30")
    hours = app.bodies("context")[0]["weather"]["hours"]
    assert [(hour["temp"], hour["rainChance"], hour["rain"]) for hour in hours] == [
        (3, None, None),
        (4, None, None),
    ]


@pytest.mark.parametrize("trouble", ["hangs", "fault", "is_there"])
async def test_one_unreadable_calendar_stops_neither_weather_nor_suggestion(
    home: Home, app: App, trouble: str
) -> None:
    await home.connect("anna", calendars=["calendar.anna", "calendar.arbeit"])
    calendar = home.calendars["arbeit"]
    setattr(
        calendar,
        trouble,
        {"hangs": True, "fault": ValueError(calendar.title), "is_there": False}[
            trouble
        ],
    )
    calendar.async_write_ha_state()
    await home.pass_time("07:00")
    # The other one alone would look like the whole week.
    assert all(
        "weather" in body and "events" not in body for body in app.bodies("context")
    )
    assert app.paths("anna")[-1] == "suggestion"
    assert len(app.pushed) == 1


async def test_weather_that_never_answers(home: Home, app: App) -> None:
    await home.connect("anna")
    home.weather.hangs = True
    await home.pass_time("07:00")
    weather = app.bodies("context")[-1]["weather"]
    assert (weather["hours"], len(weather["days"])) == ([], 2)
    assert len(app.bodies("context")[-1]["events"]) == 2
    assert len(app.pushed) == 1


async def test_without_calendar_time_and_washer(home: Home, app: App) -> None:
    await home.connect("anna", calendars=None, morning=None, washer=None)
    await home.pass_time("07:00")
    assert app.paths("anna") == ["context", "context"]
    assert "events" not in app.bodies("context")[0]
    await home.set_state("sensor.waschmaschine", "finished")
    assert app.pushed == []


@pytest.mark.parametrize(
    ("answer", "calls", "text"),
    [
        (500, 2, "Heute kein Vorschlag. Die App ist gerade nicht erreichbar."),
        (429, 1, "Heute kein Vorschlag. Die App meldet Fehler 429."),
        (
            {"title": 5, "message": ["x"]},
            1,
            "Heute kein Vorschlag. Die App ist gerade nicht erreichbar.",
        ),
    ],
)
async def test_failed_morning(
    home: Home, app: App, answer: object, calls: int, text: str
) -> None:
    await home.connect("anna")
    app.answers["suggestion"] = answer
    await home.pass_time("07:00")
    bodies = app.bodies("suggestion")
    assert len(bodies) == calls
    assert all(body == bodies[0] for body in bodies)
    [(_, notification)] = app.pushed
    assert (notification["title"], notification["message"]) == ("Kleiderschrank", text)
    assert buttons(notification) == {}


async def test_failed_tap_offers_the_same_buttons(home: Home, app: App) -> None:
    await home.connect("anna")
    await home.pass_time("07:00")
    offered = buttons(app.pushed[0][1])
    app.clear()
    app.answers["answer"] = 503
    home.now += timedelta(seconds=20)
    await home.tap("anna", offered["Zieh ich an"])
    [(_, notification)] = app.pushed
    assert (
        notification["message"]
        == "Keine Bestätigung erhalten. Bitte in der App nachsehen."
    )
    assert buttons(notification) == offered

    app.clear()
    app.answers.clear()
    await home.tap("anna", offered["Zieh ich an"])
    assert len(app.bodies("answer")) == 1
    assert app.pushed[0][1]["message"] == "Eingetragen."


async def test_last_outfit_can_only_be_worn(home: Home, app: App) -> None:
    await home.connect("anna")
    await home.pass_time("07:00")
    app.answers["answer"] = {**app.notice("Noch möglich: Hemd."), "state": "end"}
    await home.tap("anna", buttons(app.pushed[0][1])["Was anderes"])
    offered = buttons(app.pushed[-1][1])
    assert list(offered) == ["Zieh ich an"]
    assert offered["Zieh ich an"].startswith("KS_LAST_")

    app.answers["answer"] = 500
    await home.tap("anna", offered["Zieh ich an"])
    assert app.bodies("answer")[-1]["action"] == "wear"
    assert buttons(app.pushed[-1][1]) == offered


async def test_laundry_that_is_due_stands_below(home: Home, app: App) -> None:
    await home.connect("anna")
    app.answers["suggestion"] = {
        **app.notice("Pullover."),
        "id": None,
        "laundry": "Heute waschen: Hemd.",
    }
    await home.pass_time("07:00")
    [(_, notification)] = app.pushed
    assert notification["message"] == "Pullover.\nHeute waschen: Hemd."
    assert buttons(notification) == {}


async def test_washer_asks_only_when_it_finishes(home: Home, app: App) -> None:
    await home.connect("anna")
    for state in ("unavailable", "finished"):
        await home.set_state("sensor.waschmaschine", state)
    home.hass.states.async_remove("sensor.waschmaschine")
    for state in ("finished", "running"):
        await home.set_state("sensor.waschmaschine", state)
    home.hass.states.async_set("sensor.waschmaschine", "running", {"rest": 5})
    await home.settle()
    assert app.calls == []

    app.answers["washer"] = {
        "ask": False,
        "wash": None,
        "count": 0,
        "message": "Der Wäschekorb ist leer.",
    }
    await home.set_state("sensor.waschmaschine", "finished")
    assert app.paths("anna") == ["washer"]
    assert app.pushed == []


async def test_failed_answer_about_the_laundry(home: Home, app: App) -> None:
    await home.connect("anna")
    await home.set_state("sensor.waschmaschine", "finished")
    asked = buttons(app.pushed[0][1])
    app.answers["washer"] = 500
    app.clear()
    home.now += timedelta(seconds=20)
    await home.tap("anna", asked["Ja"])
    [(_, notification)] = app.pushed
    assert (
        notification["message"]
        == "Keine Bestätigung erhalten. Bitte in der App nachsehen."
    )
    assert buttons(notification) == asked


async def test_two_people_do_not_cross_or_wait(home: Home, app: App) -> None:
    anna, ben = await home.connect("anna"), await home.connect("ben")
    app.hold["anna"] = asyncio.Event()
    await home.pass_time("06:59")
    app.clear()
    clock = asyncio.create_task(home.pass_time("07:00"))
    await home.settle(until=lambda: len(app.pushed) == 1)
    assert app.pushed[0][0] == "ben"
    app.hold.pop("anna").set()
    await clock
    assert {who for who, _ in app.pushed} == {"anna", "ben"}
    titles = {
        who: {event["title"] for event in body["events"]}
        for who, path, body in app.calls
        if path == "context"
    }
    assert not titles["anna"] & titles["ben"] - {"x" * 200}

    of_ben = buttons(next(sent for who, sent in app.pushed if who == "ben"))[
        "Zieh ich an"
    ]
    assert ben.entry_id in of_ben and anna.entry_id not in of_ben
    app.clear()
    await home.tap("ben", of_ben)
    assert app.paths("ben") == ["answer"]
    assert app.paths("anna") == []
    assert [who for who, _ in app.pushed] == ["ben"]

    app.clear()
    await home.set_state("sensor.waschmaschine", "finished")
    assert sorted(who for who, _ in app.pushed) == ["anna", "ben"]


async def test_buttons_in_home_assistant(home: Home, app: App) -> None:
    await home.connect("anna")
    await home.press("button.kleiderschrank_anna_check_connection")
    [note] = home.hass.data["persistent_notification"].values()
    assert note["message"].split("\n\n") == [
        "**Die Verbindung steht.**",
        "Wetter: 48 Stunden, 2 Tage",
        "Termine in den nächsten 7 Tagen: 2",
        "Handy: gefunden",
        "Vorschlag am Morgen: 07:00 Uhr",
    ]
    app.answers["context"] = web_page = 404
    home.calendars["anna"].is_there = False
    home.calendars["anna"].async_write_ha_state()
    await home.press("button.kleiderschrank_anna_check_connection")
    [note] = home.hass.data["persistent_notification"].values()
    assert f"Status {web_page}" in note["message"]
    assert "calendar.anna fehlt oder ist gestört" in note["message"]

    app.clear()
    await home.press("button.kleiderschrank_anna_send_suggestion")
    assert app.paths("anna") == ["suggestion"]
    assert len(app.pushed) == 1


async def test_unload_leaves_nothing_behind(home: Home, app: App) -> None:
    entry = await home.connect("anna")
    assert await home.hass.config_entries.async_unload(entry.entry_id)
    before = home.hass.bus.async_listeners()
    assert await home.hass.config_entries.async_setup(entry.entry_id)
    assert home.hass.bus.async_listeners() != before
    app.hold["anna"] = asyncio.Event()
    entry.runtime_data._on_morning(home.now)
    await home.settle(until=lambda: len(app.calls) == 1)
    assert await home.hass.config_entries.async_unload(entry.entry_id)
    await home.settle()
    assert home.hass.bus.async_listeners() == before
    app.clear()
    await home.pass_time("07:00")
    await home.set_state("sensor.waschmaschine", "finished")
    assert app.calls == app.pushed == []


async def test_one_odd_forecast_loses_only_itself(
    home: Home, app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def hourly() -> list[dict]:
        return [
            {"datetime": at, "native_temperature": 3}
            for at in ("2026-02-30T10:00:00+00:00", "x", "2026-12-23T10:00:00+00:00")
        ]

    monkeypatch.setattr(home.weather, "async_forecast_hourly", hourly)
    await home.connect("anna")
    await home.pass_time("06:30")
    [body] = app.bodies("context")
    assert [hour["at"] for hour in body["weather"]["hours"]] == [
        "2026-12-23T11:00:00+01:00"
    ]
    assert len(body["events"]) == 2


async def test_title_with_half_a_character(home: Home, app: App) -> None:
    await home.connect("anna")
    calendar = home.calendars["anna"]
    calendar.title = "x\ud83d"
    await home.pass_time("06:30")
    [body] = app.bodies("context")
    assert body["events"][1]["title"] == "x?"


async def test_check_reports_instead_of_failing(
    home: Home, app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fail(*_: object) -> None:
        raise ValueError("Text")

    await home.connect("anna")
    monkeypatch.setattr(readings, "read_events", fail)
    await home.press("button.kleiderschrank_anna_check_connection")
    [note] = home.hass.data["persistent_notification"].values()
    assert note["message"].startswith("**Die Prüfung wurde abgebrochen (ValueError).**")


async def test_suggestion_does_not_wait_longer_than_its_limit(
    home: Home, app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    await home.connect("anna", morning="06:11:00")
    monkeypatch.setattr(wardrobe, "CONTEXT_LIMIT", 0.2)
    app.hold["context"] = asyncio.Event()
    clock = asyncio.create_task(home.pass_time("06:11"))
    await home.settle(until=lambda: len(app.pushed) == 1)
    names = {task.get_name() for task in asyncio.all_tasks()}
    assert "kleiderschrank context" in names
    assert app.paths("anna") == ["context", "suggestion"]
    app.hold.pop("context").set()
    await clock


async def test_units_of_the_united_states(home: Home, app: App) -> None:
    await home.connect("anna")
    home.hass.config.units = US_CUSTOMARY_SYSTEM
    home.weather.rain = 5.08
    home.weather.async_write_ha_state()
    await home.pass_time("06:30")
    weather = app.bodies("context")[0]["weather"]
    assert weather["unit"] == "F"
    assert weather["hours"][0]["temp"] == pytest.approx(36.5, abs=0.6)
    # Always in mm: 0.2 inches.
    assert weather["hours"][0]["rain"] == 5.08


async def test_only_the_first_200_appointments(home: Home, app: App) -> None:
    await home.connect("anna")
    start = home.now
    home.calendars["anna"].events = [
        CalendarEvent(
            start=start + timedelta(minutes=minute),
            end=start + timedelta(minutes=minute + 1),
            summary=str(minute),
        )
        for minute in reversed(range(250))
    ]
    await home.pass_time("06:30")
    titles = [event["title"] for event in app.bodies("context")[0]["events"]]
    assert titles == [str(minute) for minute in range(200)]


async def test_seven_days_across_a_clock_change(home: Home, app: App) -> None:
    await home.connect("anna")
    home.now = home.now.replace(month=3, day=25)
    await home.press("button.kleiderschrank_anna_check_connection")
    assert [at.isoformat() for at in home.calendars["anna"].asked] == [
        "2026-03-25T00:00:00+01:00",
        "2026-04-01T00:00:00+02:00",
    ]


async def test_tells_the_hours_with_sun(home: Home, app: App, monkeypatch) -> None:
    at = "2026-12-23T%02d:00:00+01:00"
    conditions = ["sunny", "partlycloudy", "cloudy", "clear-night", None]

    async def hourly() -> list[dict]:
        return [
            {
                "datetime": at % (10 + i),
                "temperature": 4,
                **({"condition": one} if one else {}),
            }
            for i, one in enumerate(conditions)
        ]

    monkeypatch.setattr(home.weather, "async_forecast_hourly", hourly)
    await home.connect("anna")
    await home.pass_time("06:30")
    hours = app.bodies("context")[0]["weather"]["hours"]
    # Without a condition nothing is said about it.
    assert [hour.get("sun") for hour in hours] == [True, True, False, False, None]
    assert "sun" not in hours[-1]


async def test_forecast_without_a_present_condition(home: Home, app: App) -> None:
    await home.connect("anna")
    home.weather._attr_condition = None
    home.weather.async_write_ha_state()
    assert home.hass.states.get("weather.zuhause").state == "unknown"
    await home.pass_time("06:30")
    assert len(app.bodies("context")[0]["weather"]["hours"]) == 48


async def test_missing_devices_are_reported_as_a_repair(home: Home, app: App) -> None:
    def issues() -> set[str]:
        return {
            issue.translation_key
            for issue in ir.async_get(home.hass).issues.values()
            if issue.domain == "kleiderschrank"
        }

    entry = await home.connect("anna")
    state = home.hass.states.get("weather.zuhause")
    home.hass.states.async_remove("weather.zuhause")
    await home.pass_time("06:30")
    assert issues() == {"weather_missing"}
    home.hass.states.async_set("weather.zuhause", state.state, state.attributes)
    await home.pass_time("07:00")
    assert issues() == set()

    dr.async_get(home.hass).async_remove_device(home.phones["anna"])
    await home.pass_time("07:30")
    assert issues() == {"phone_missing"}
    step = await home.flow(
        None, {"handler": "kleiderschrank", "entry_id": entry.entry_id}
    )
    changed = home.devices("anna", phone=home.phones["ben"], washer=None)
    step = await home.flow(step, changed)
    assert step["reason"] == "reconfigure_successful"
    assert issues() == set()

    dr.async_get(home.hass).async_remove_device(home.phones["ben"])
    await home.pass_time("08:00")
    assert issues() == {"phone_missing"}
    await home.hass.config_entries.async_remove(entry.entry_id)
    assert issues() == set()
