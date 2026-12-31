"""What the reader of the laundry basket sees goes to the app of everybody."""

import asyncio
import re
from typing import Any

import pytest
from conftest import App, Home
from homeassistant.const import EVENT_CALL_SERVICE, MATCH_ALL
from homeassistant.core import Event, ServiceCall

A, B = "E280691500004028EF335E5C", "E28011606000020786EDD9E6"


def near(tag: str, age: int = 3) -> dict[str, Any]:
    """Say what is held to the reader."""
    return {"tag": tag, "age": age}


@pytest.fixture
def signals(home: Home) -> list[dict[str, Any]]:
    """What the reader is told."""
    found: list[dict[str, Any]] = []

    async def answer(call: ServiceCall) -> None:
        found.append(dict(call.data))

    home.hass.services.async_register("esphome", "waeschekorb_antwort", answer)
    return found


async def test_an_arrival_goes_to_everybody_at_once(
    home: Home, app: App, signals: list, log: list[str]
) -> None:
    await home.connect("anna")
    await home.connect("ben")
    await home.basket("arrival", {A: 200, B: 7200}, seen=["E280"])
    assert sorted(person for person, _, _ in app.calls) == ["anna", "ben"]
    sure = {"isSure": True, "leftAt": None}
    for body in app.bodies("basket"):
        assert body == {
            "key": body["key"],
            "tags": [B, A],
            "seen": ["E280"],
            "arrivals": [
                {"tag": A, "beganAt": "2026-12-23T05:06:41+00:00", **sure},
                {"tag": B, "beganAt": "2026-12-23T03:10:01+00:00", **sure},
            ],
            "near": [],
            "complete": True,
            "learning": False,
            "trouble": None,
            "heardAt": "2026-12-23T05:10:01+00:00",
        }
    assert signals == []
    # Whose tag it is concerns nobody who reads along.
    own = "\n".join(line for line in log if " custom_components." in line)
    assert A not in own and B not in own


async def test_no_tag_gets_into_an_event(home: Home, app: App, signals: list) -> None:
    # The recorder writes all of them into the database.
    await home.connect("anna")
    events: list[Event] = []
    home.hass.bus.async_listen(MATCH_ALL, events.append)
    app.answers["basket"] = {"ok": True, "state": "connected", "seconds": 0}
    await home.basket("near", {A: 200}, near=[near(B)], seen=[B])
    assert app.bodies("basket") and signals
    assert any(event.event_type == EVENT_CALL_SERVICE for event in events)
    for event in events:
        assert A not in str(event.data) and B not in str(event.data)
    for state in home.hass.states.async_all():
        assert A not in str(state.as_dict()) and B not in str(state.as_dict())


async def test_an_arrival_is_told_until_the_app_knows_it(home: Home, app: App) -> None:
    await home.connect("anna")
    app.answers["basket"] = 500
    await home.basket("arrival", {A: 200})
    first, again = app.bodies("basket")
    assert first == again
    del app.answers["basket"]
    # The reader is asked again; since when it is there has not changed by that.
    home.now = home.now.replace(minute=home.now.minute + 5)
    await home.basket("state", {A: 501})
    assert len(app.bodies("basket")) == 3
    began = app.bodies("basket")[-1]["arrivals"][0]["beganAt"]
    assert began == "2026-12-23T05:06:40+00:00"
    # From now on it is only there.
    await home.basket("state", {A: 520, B: 190})
    assert [one["tag"] for one in app.bodies("basket")[-1]["arrivals"]] == [B]
    await home.basket("arrival", {A: 530, B: 200})
    assert len(app.bodies("basket")) == 4
    # Back after it was away, it is a new one.
    await home.basket("arrival", {A: 185, B: 210})
    assert [one["tag"] for one in app.bodies("basket")[-1]["arrivals"]] == [A]


async def test_what_came_and_left_is_told_once(home: Home, app: App) -> None:
    await home.connect("anna")
    # It lay there for an hour, and nobody could be told.
    left = {"tag": A, "age": 7200, "gone": 3600, "sure": True}
    await home.basket("state", left=[left])
    body = app.bodies("basket")[-1]
    assert body["tags"] == []
    stay = {"tag": A, "beganAt": "2026-12-23T03:10:01+00:00", "isSure": True}
    assert body["arrivals"] == [stay | {"leftAt": "2026-12-23T04:10:01+00:00"}]
    await home.basket("state", left=[left])
    assert len(app.bodies("basket")) == 1
    # The next stay of the same tag is another one, and so is its end.
    await home.basket("arrival", {A: 200}, left=[left])
    assert [one["leftAt"] for one in app.bodies("basket")[-1]["arrivals"]] == [None]
    ended = {"tag": A, "age": 200, "gone": 10, "sure": True}
    await home.basket("state", left=[left, ended])
    (stay,) = app.bodies("basket")[-1]["arrivals"]
    assert stay["leftAt"] == "2026-12-23T05:09:51+00:00"
    await home.basket("state", left=[left, ended])
    assert len(app.bodies("basket")) == 3


async def test_the_reader_hears_what_became_of_it(
    home: Home, app: App, signals: list
) -> None:
    await home.connect("anna")
    for state, seconds in (("connected", 0), ("several", 40), ("waiting", 55)):
        app.answers["basket"] = {"ok": True, "state": state, "seconds": seconds}
        await home.basket("near", near=[near(A)], learning=True)
        assert signals.pop() == {"zustand": state, "sekunden": seconds}
        body = app.bodies("basket")[-1]
        assert body["near"] == [{"tag": A, "cameAt": "2026-12-23T05:09:58+00:00"}]
        assert body["learning"] is True
    for strange in ({"state": "x"}, {"state": "waiting"}, {"state": 1, "seconds": 5}):
        app.answers["basket"] = {"ok": True, **strange}
        await home.basket("near", near=[near(A)], learning=True)
        assert signals == []


async def test_a_reader_that_cannot_be_told_does_not_matter(
    home: Home, app: App
) -> None:
    await home.connect("anna")
    app.answers["basket"] = {"ok": True, "state": "connected", "seconds": 0}
    await home.basket("near", near=[near(A)])
    await home.basket("near", near=[near(B)])
    assert len(app.bodies("basket")) == 2


async def test_a_reader_that_does_not_answer_is_asked_again(
    home: Home, app: App, log: list[str]
) -> None:
    await home.connect("anna")
    home.hass.bus.async_fire(
        "esphome.waeschekorb", {"reader": "waeschekorb", "reason": "arrival"}
    )
    await home.settle()
    assert app.calls == []
    await home.basket("arrival", {A: 200})
    home.stand = None
    home.hass.bus.async_fire(
        "esphome.waeschekorb", {"reader": "waeschekorb", "reason": "arrival"}
    )
    await home.settle()
    assert len(app.bodies("basket")) == 1
    assert not any(re.search(r"^(WARNING|ERROR) custom_comp", line) for line in log)
    await home.basket("state", {A: 200, B: 200})
    assert [one["tag"] for one in app.bodies("basket")[-1]["arrivals"]] == [B]


async def test_a_day_with_a_quiet_basket_wakes_nobody(home: Home, app: App) -> None:
    await home.connect("anna", morning=None)
    await home.basket(tags={A: 300})
    assert len(app.bodies("basket")) == 1
    # Nothing new: it goes along with the weather, so that the app knows the reader is there.
    for _ in range(3):
        await home.basket(tags={A: 300})
    assert len(app.bodies("basket")) == 1
    await home.pass_time("06:28")
    await home.basket(tags={A: 1380})
    # Meanwhile it was taken out. The app hears what is there now, not what was.
    home.stand["tags"] = []
    await home.pass_time("06:30")
    first, second = app.bodies("basket")
    assert (second["tags"], second["near"], second["arrivals"]) == ([], [], [])
    assert first["key"] != second["key"]
    assert second["heardAt"] == "2026-12-23T05:30:01+00:00"
    # From then on it is silent, and nobody says otherwise.
    await home.pass_time("07:30")
    assert len(app.bodies("basket")) == 2


async def test_the_half_hour_brings_no_arrival(home: Home, app: App) -> None:
    await home.connect("anna", morning=None)
    app.answers["basket"] = 500
    await home.pass_time("06:28")
    await home.basket("arrival", {A: 200})
    del app.answers["basket"]
    await home.pass_time("06:30")
    assert app.bodies("basket")[-1]["tags"] == [A]
    assert app.bodies("basket")[-1]["arrivals"] == []
    # The reader brings it with its next report.
    await home.basket("state", {A: 500})
    assert [one["tag"] for one in app.bodies("basket")[-1]["arrivals"]] == [A]


async def test_without_a_reader_nothing_is_sent(home: Home, app: App) -> None:
    await home.connect("anna")
    await home.pass_time("07:30")
    assert app.bodies("basket") == []


async def test_what_has_left_the_basket_is_told(home: Home, app: App) -> None:
    await home.connect("anna")
    await home.basket(tags={A: 300, B: 300})
    # After a start the reader does not know yet.
    await home.basket(complete=False)
    await home.basket(tags={B: 300})
    assert [body["tags"] for body in app.bodies("basket")] == [[B, A], [B]]


async def test_trouble_is_told_once(home: Home, app: App) -> None:
    await home.connect("anna")
    await home.basket()
    await home.basket(complete=False, trouble="silent")
    await home.basket(complete=False, trouble="silent")
    await home.basket(complete=False, trouble="something new")
    assert [body["trouble"] for body in app.bodies("basket")] == [None, "silent"]


async def test_one_call_at_a_time(home: Home, app: App) -> None:
    await home.connect("anna")
    app.hold["basket"] = asyncio.Event()

    def fire(reason: str) -> None:
        event = {"reader": "waeschekorb", "reason": reason}
        home.hass.bus.async_fire("esphome.waeschekorb", event)

    await_first = asyncio.create_task(home.basket("arrival", {A: 200}))
    await home.settle(lambda: len(app.bodies("basket")) == 1)
    home.stand |= {
        "tags": [
            {"tag": A, "age": 200, "sure": True},
            {"tag": B, "age": 200, "sure": True},
        ],
        "near": [near(B)],
        "learning": True,
    }
    fire("near")
    fire("state")
    app.hold["basket"].set()
    await await_first
    await home.settle()
    _, second = app.bodies("basket")
    assert (second["tags"], second["learning"]) == ([B, A], True)
    assert [one["tag"] for one in second["near"]] == [B]


async def test_no_phone_speaks_for_the_reader(home: Home, app: App) -> None:
    await home.connect("anna")
    await home.basket()
    app.calls.clear()
    home.stand["tags"] = [{"tag": A, "age": 200, "sure": True}]
    event = {
        "event_type": "esphome.waeschekorb",
        "event_data": {"reader": "waeschekorb", "reason": "arrival"},
    }
    asked = home.asked
    async with home.session.post(
        f"{home.url}/api/webhook/{home.webhooks['ben']}",
        json={"type": "fire_event", "data": event},
    ) as response:
        assert response.status == 200
    await home.settle()
    assert app.calls == [] and home.asked == asked


@pytest.mark.parametrize("event", [{"reader": "../x"}, {"reader": None}, {"reason": 1}])
async def test_a_strange_event_asks_nobody(
    home: Home, app: App, event: dict[str, Any]
) -> None:
    await home.connect("anna")
    await home.basket()
    app.calls.clear()
    home.stand["trouble"] = "silent"
    usual = {"reader": "waeschekorb", "reason": "state"}
    home.hass.bus.async_fire("esphome.waeschekorb", usual | event)
    await home.settle()
    assert app.calls == []


@pytest.mark.parametrize(
    "broken",
    [
        {"tags": [{"tag": "E280xyz1", "age": 1}]},
        {"tags": [{"tag": A.lower(), "age": 1}]},
        {"tags": [{"tag": A, "age": -1}]},
        {"tags": [{"tag": A, "age": 10**30}]},
        {"tags": [{"tag": A, "age": True}]},
        {"tags": [{"tag": A}]},
        {"tags": [A]},
        {"tags": [{"tag": A, "age": 1}] * 1000},
        {"tags": None},
        {"left": [{"tag": A, "age": 100}]},
        {"left": [{"tag": A, "age": 100, "gone": 101}]},
        {"left": [{"tag": A, "age": 100, "gone": 1}] * 51},
        {"left": None},
        {"near": {}},
        {"near": [near("../x")]},
        {"seen": [7]},
        {"seen": f"{A},{B}"},
        {"trouble": None},
    ],
)
async def test_nonsense_is_not_passed_on(
    home: Home, app: App, broken: dict[str, Any]
) -> None:
    await home.connect("anna")
    await home.basket("near", **{"near": [near(A)], "tags": None} | {"seen": []})
    app.calls.clear()
    home.stand |= broken
    event = {"reader": "waeschekorb", "reason": "near"}
    home.hass.bus.async_fire("esphome.waeschekorb", event)
    await home.settle()
    assert app.calls == []


async def test_an_older_app_is_left_alone(home: Home, app: App, log: list[str]) -> None:
    await home.connect("anna", morning=None)
    app.answers["basket"] = 404
    await home.basket("arrival", {A: 200})
    assert len(app.bodies("basket")) == 1
    await home.basket("arrival", {A: 200, B: 200})
    await home.basket(tags={A: 200})
    assert len(app.bodies("basket")) == 1
    assert not any(re.search(r"^WARNING custom_components", line) for line in log)
    # Perhaps it has been updated in the meantime.
    del app.answers["basket"]
    await home.pass_time("06:29")
    await home.basket(tags={A: 200})
    await home.pass_time("06:30")
    await home.basket("arrival", {A: 200, B: 200})
    assert len(app.bodies("basket")) == 3


async def test_diagnostics_tell_only_that_there_is_one(home: Home, app: App) -> None:
    entry = await home.connect("anna")
    path = f"/api/diagnostics/config_entry/{entry.entry_id}"
    await home.basket(tags={A: 200})
    found = await home.request("GET", path)
    assert found["data"]["last_status"] == {"basket": 200}
    assert A not in str(found["data"])
