"""Messages that wait in the app, whatever they are about."""

import asyncio
from datetime import datetime
from typing import Any

import pytest
from conftest import App, Home, buttons

from custom_components.kleiderschrank.wardrobe import UNCONFIRMED

EVENING = "2026-12-23T19:30:00.000Z"
TOMORROW = "2026-12-24T19:30:00.000Z"
SUBJECT = "rating:0f8fad5b-d9cb-469f-a165-70867728950e"


def message(**changes: Any) -> dict[str, Any]:
    return {
        "id": SUBJECT,
        "tag": "rating",
        "title": "Wie war dein Outfit heute?",
        "message": "Pullover, Jeans.",
        "path": "/?tag=heute",
        "imageUrl": None,
        "actions": [
            {"id": "super", "title": "Super"},
            {"id": "okay", "title": "Okay"},
            {"id": "never", "title": "Nicht nochmal"},
        ],
    } | changes


def announce(app: App, at: object = EVENING) -> None:
    app.answers["context"] = {"ok": True, "messagesAt": at}


def wait(app: App, *messages: object, at: object = TOMORROW) -> None:
    app.answers["messages"] = {"messages": list(messages), "messagesAt": at}


async def evening(home: Home, app: App) -> dict[str, Any]:
    """Let the question come and return it."""
    announce(app)
    wait(app, message())
    await home.connect("anna", morning=None)
    await home.pass_time("20:30")
    [(phone, question)] = app.pushed
    assert phone == "anna"
    # From then on the app names the next day.
    announce(app, TOMORROW)
    app.clear()
    return question


async def test_asks_at_the_time_the_app_names(home: Home, app: App) -> None:
    announce(app, "2026-12-23T19:17:00.000Z")
    wait(app, message(imageUrl=f"{app.origin}/api/outfit-image/abc"))
    await home.connect("anna", morning=None)
    await home.pass_time("20:16")
    assert app.bodies("messages") == []
    announce(app, TOMORROW)
    await home.pass_time("20:17")
    [body] = app.bodies("messages")
    assert body == {"key": f"mitteilungen-{int(home.now.timestamp() * 1000)}"}
    [(_, question)] = app.pushed
    assert (question["title"], question["message"]) == (
        "Wie war dein Outfit heute?",
        "Pullover, Jeans.",
    )
    assert question["data"]["tag"] == "kleiderschrank-rating"
    assert question["data"]["url"] == f"{app.origin}/?tag=heute"
    assert question["data"]["image"] == f"{app.origin}/api/outfit-image/abc"
    assert list(buttons(question)) == ["Super", "Okay", "Nicht nochmal"]
    await home.pass_time("23:59")
    assert len(app.bodies("messages")) == 1


async def test_a_new_time_takes_the_place_of_the_old_one(home: Home, app: App) -> None:
    announce(app)
    wait(app)
    await home.connect("anna", morning=None)
    await home.pass_time("12:00")
    announce(app, "2026-12-23T20:15:00.000Z")
    await home.pass_time("20:59")
    assert app.bodies("messages") == []
    # Switched off
    announce(app, None)
    await home.pass_time("23:00")
    assert app.bodies("messages") == []


async def test_an_older_app_is_never_asked(home: Home, app: App) -> None:
    await home.connect("anna", morning=None)
    await home.pass_time("23:59")
    assert set(app.paths("anna")) == {"context"}


async def test_what_waits_already_comes_at_once(home: Home, app: App) -> None:
    announce(app, "2026-12-23T06:00:00.000Z")
    wait(app, message(), at="2026-12-23T06:00:00.000Z")
    await home.connect("anna", morning=None)
    await home.pass_time("07:30")
    # An app that always says "now" is asked once a minute at most.
    assert len(app.bodies("messages")) <= 60
    assert len(app.pushed) == len(app.bodies("messages"))


async def test_unloaded_it_asks_no_more(home: Home, app: App) -> None:
    announce(app)
    entry = await home.connect("anna", morning=None)
    await home.pass_time("20:00")
    await home.hass.config_entries.async_unload(entry.entry_id)
    app.clear()
    await home.pass_time("21:00")
    assert app.calls == []


async def test_answer_is_passed_back_as_it_came(home: Home, app: App) -> None:
    question = await evening(home, app)
    app.answers["messages/answer"] = {"message": None}
    tapped = buttons(question)["Okay"]
    await home.tap("anna", tapped)
    [body] = app.bodies("messages/answer")
    assert body == {
        "key": "_".join(tapped.split("_")[:3]) + "_okay",
        "id": SUBJECT,
        "action": "okay",
    }
    assert 8 <= len(body["key"]) <= 100
    assert app.pushed == []
    # Twice it is the same call.
    await home.tap("anna", tapped)
    assert app.bodies("messages/answer") == [body, body]


async def test_answer_to_an_answer(home: Home, app: App) -> None:
    question = await evening(home, app)
    more = [{"id": "favorite", "title": "Zu den Favoriten"}]
    app.answers["messages/answer"] = {
        "message": message(message="Zu den Favoriten nehmen?", actions=more)
    }
    await home.tap("anna", buttons(question)["Super"])
    [(_, offer)] = app.pushed
    assert offer["message"] == "Zu den Favoriten nehmen?"
    assert offer["data"]["tag"] == question["data"]["tag"]
    app.clear()
    await home.tap("anna", buttons(offer)["Zu den Favoriten"])
    assert app.bodies("messages/answer")[0]["action"] == "favorite"


async def test_lost_answer_can_be_given_again(home: Home, app: App) -> None:
    question = await evening(home, app)
    app.answers["messages/answer"] = 500
    await home.tap("anna", buttons(question)["Nicht nochmal"])
    first, again = app.bodies("messages/answer")
    assert first == again
    [(_, unconfirmed)] = app.pushed
    assert unconfirmed["message"] == UNCONFIRMED
    assert unconfirmed["data"]["tag"] == question["data"]["tag"]
    # The same ids, so that it still counts once.
    assert buttons(unconfirmed) == buttons(question)


async def test_answer_after_a_restart(home: Home, app: App) -> None:
    question = await evening(home, app)
    [entry] = home.hass.config_entries.async_entries("kleiderschrank")
    await home.hass.config_entries.async_reload(entry.entry_id)
    app.answers["messages/answer"] = 500
    await home.tap("anna", buttons(question)["Super"])
    [(_, unconfirmed)] = app.pushed
    # What the buttons were called is not known any more.
    assert (unconfirmed["message"], buttons(unconfirmed)) == (UNCONFIRMED, {})
    assert unconfirmed["data"]["tag"] == question["data"]["tag"]
    app.answers["messages/answer"] = {"message": None}
    app.clear()
    await home.tap("anna", buttons(question)["Super"])
    assert app.bodies("messages/answer")[0]["id"] == SUBJECT


async def test_only_the_own_phone_answers(home: Home, app: App) -> None:
    question = await evening(home, app)
    await home.tap("ben", buttons(question)["Super"])
    assert app.calls == []


async def test_messages_that_did_not_arrive_are_fetched_again(
    home: Home, app: App
) -> None:
    announce(app)
    app.answers["messages"] = 500
    await home.connect("anna", morning=None)
    await home.pass_time("20:30")
    first, *more = app.bodies("messages")
    assert all(body == first for body in more)
    assert app.pushed == []
    # The app may have taken them for delivered, so the key stays the same.
    announce(app, TOMORROW)
    wait(app, message())
    app.clear()
    await home.pass_time("21:00")
    assert app.bodies("messages") == [first]
    assert len(app.pushed) == 1
    app.clear()
    await home.pass_time("22:00")
    assert app.bodies("messages") == []


async def test_an_app_that_was_set_back_is_left_alone(
    home: Home, app: App, caplog: pytest.LogCaptureFixture
) -> None:
    announce(app)
    app.answers["messages"] = 500
    await home.connect("anna", morning=None)
    await home.pass_time("20:30")
    # The version before knows no messages, and names no time for them.
    app.answers["messages"] = 404
    app.answers["context"] = {"ok": True}
    app.clear()
    caplog.clear()
    await home.pass_time("23:59")
    assert len(app.bodies("messages")) == 1
    ours = [r for r in caplog.records if r.name.startswith("custom_components")]
    assert ours == []
    # With the newer one again they come.
    announce(app, "2026-12-24T19:30:00.000Z")
    wait(app, message(), at="2026-12-25T19:30:00.000Z")
    await home.pass_time("20:30")
    assert len(app.pushed) == 1


async def test_what_stays_broken_is_not_asked_for_ever(home: Home, app: App) -> None:
    announce(app)
    app.answers["messages"] = 500
    await home.connect("anna", morning=None)
    await home.pass_time("20:30")
    announce(app, TOMORROW)
    await home.pass_time("23:00")
    app.clear()
    await home.pass_time("07:00")
    assert app.bodies("messages") == []


async def test_lost_answer_with_two_messages(home: Home, app: App) -> None:
    announce(app)
    other = message(
        id="laundry:7",
        tag="laundry",
        title="Wäsche",
        message="Heute waschen?",
        actions=[{"id": "yes", "title": "Ja"}],
    )
    wait(app, message(), other)
    await home.connect("anna", morning=None)
    await home.pass_time("20:30")
    question, laundry = (shown for _, shown in app.pushed)
    announce(app, TOMORROW)
    app.answers["messages/answer"] = 500
    for shown in (question, laundry):
        app.clear()
        await home.tap("anna", next(iter(buttons(shown).values())))
        [(_, unconfirmed)] = app.pushed
        assert unconfirmed["data"]["tag"] == shown["data"]["tag"]
        assert buttons(unconfirmed) == buttons(shown)


async def test_after_a_long_time_nothing_old_is_shown(home: Home, app: App) -> None:
    announce(app)
    app.answers["messages"] = 500
    await home.connect("anna", morning=None)
    await home.pass_time("20:30")
    old = app.bodies("messages")[0]
    app.answers["context"] = 500
    await home.pass_time("07:00")
    app.clear()
    announce(app, TOMORROW)
    wait(app)
    await home.pass_time("07:30")
    assert all(body != old for body in app.bodies("messages"))
    assert app.pushed == []


async def test_two_people(home: Home, app: App) -> None:
    announce(app)
    wait(app, message())
    await home.connect("anna", morning=None)
    await home.connect("ben", morning=None)
    await home.pass_time("20:30")
    assert sorted(phone for phone, _ in app.pushed) == ["anna", "ben"]
    questions = dict(app.pushed)
    announce(app, TOMORROW)
    app.clear()
    app.answers["messages/answer"] = {"message": None}
    await home.tap("ben", buttons(questions["ben"])["Super"])
    assert app.paths("ben") == ["messages/answer"]
    assert app.paths("anna") == []


@pytest.mark.parametrize(
    "broken",
    [
        None,
        "x",
        {"id": SUBJECT},
        message(id=5),
        message(id="rating:mit leerzeichen"),
        message(id="x" * 200),
        message(title=" "),
        message(message="command_volume_level"),
    ],
)
async def test_what_is_no_message_is_not_shown(
    home: Home, app: App, broken: object
) -> None:
    announce(app)
    wait(app, broken, message())
    await home.connect("anna", morning=None)
    await home.pass_time("20:30")
    assert [shown["message"] for _, shown in app.pushed] == ["Pullover, Jeans."]


async def test_only_what_leads_to_the_app(home: Home, app: App) -> None:
    announce(app)
    actions = [
        {"id": "super", "title": "Super"},
        {"id": "Mit_Strich", "title": "X"},
        {"id": "okay"},
        "x",
    ]
    wait(
        app,
        message(
            path="https://example.com",
            tag="../x",
            imageUrl="https://example.com/x.png",
            actions=actions,
        ),
    )
    await home.connect("anna", morning=None)
    await home.pass_time("20:30")
    [(_, shown)] = app.pushed
    assert shown["data"]["url"] == app.origin
    assert shown["data"]["tag"] == "kleiderschrank-rating"
    assert "image" not in shown["data"]
    assert list(buttons(shown)) == ["Super"]


@pytest.mark.parametrize("at", ["gestern", 5, "2026-12-23T19:30:00", {}])
async def test_a_time_that_is_none(home: Home, app: App, at: object) -> None:
    announce(app, at)
    await home.connect("anna", morning=None)
    await home.pass_time("23:00")
    assert set(app.paths("anna")) == {"context"}


async def test_slow_answer_does_not_ask_twice(home: Home, app: App) -> None:
    announce(app)
    wait(app, message())
    app.hold["messages"] = asyncio.Event()
    await home.connect("anna", morning=None)
    await home.pass_time("20:29")
    home.now = datetime.fromisoformat("2026-12-23T20:29:01+01:00")

    async def answer() -> None:
        await asyncio.sleep(0.3)
        app.hold["messages"].set()

    task = asyncio.create_task(answer())
    await home.pass_time("20:30")
    await task
    await home.settle()
    assert len(app.bodies("messages")) == 1
    assert len(app.pushed) == 1
