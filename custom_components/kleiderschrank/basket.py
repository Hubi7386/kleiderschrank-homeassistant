"""Passes on what the reader of the laundry basket sees, see esphome/ in the repository.

The reader only says that there is news. What lies in the basket is asked for with an action,
because events are written into the database of Home Assistant and answers are not.

Whose a tag is, only the app knows, and it tells each person only about their own. So everybody's
app gets the same list, and nothing about a tag is logged or shown here.
"""

import re
from collections.abc import Awaitable, Callable, Coroutine
from datetime import datetime, timedelta
from typing import Any, NamedTuple

from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from .api import Answer

EVENT = "esphome.waeschekorb"
# The actions of the reader are called like the device, followed by these.
ACTION_ANSWER = "_antwort"
ACTION_STATE = "_stand"
# It reports every 5 minutes. After three missing ones it is not there.
STILL_THERE = timedelta(minutes=15)
# The reader tells ages in whole seconds, so the beginning of the same stay varies a little.
# Between two stays lie many minutes.
SAME_STAY = timedelta(minutes=1)
MAX_TAGS = 100
MAX_LEFT = 50
MAX_AGE_S = 10 * 365 * 24 * 3600

_TAG = re.compile(r"(?:[0-9A-F]{4}){1,31}")
_READER = re.compile(r"[a-z0-9-]{1,63}")
_REASONS = ("arrival", "near", "state")
_TROUBLES = ("silent", "region", "command")
_STATES = ("connected", "several", "waiting")


class Stay(NamedTuple):
    """A tag, and from when to when it is where it is."""

    tag: str
    since: datetime
    # Whether the reader knows that it was away before.
    is_sure: bool
    # None: it is still there.
    left: datetime | None


class State(NamedTuple):
    """What the reader sees."""

    tags: list[Stay]
    # What has left again; perhaps nobody could be told that it was there.
    left: list[Stay]
    seen: list[str]
    near: list[Stay]
    complete: bool
    learning: bool
    trouble: str | None
    heard_at: datetime


class Basket:
    """The laundry basket as one person's app hears of it."""

    def __init__(
        self,
        hass: HomeAssistant,
        call: Callable[[dict[str, Any]], Awaitable[Answer]],
        run: Callable[[Coroutine[Any, Any, None], str], object],
    ) -> None:
        """Take the way to the app and the way to work in the background."""
        self._hass, self._call, self._run = hass, call, run
        self._reader: str | None = None
        self._heard_at: datetime | None = None
        # What the app knows
        self._known_tags: set[str] | None = None
        self._known_trouble: str | None = None
        self._known_stays: list[Stay] = []
        # Why the reader is to be asked next
        self._reasons: set[str] = set()
        self._is_working = False
        # The app is older than the reader.
        self._is_unknown = False

    @callback
    def listen(self) -> CALLBACK_TYPE:
        """Listen to the reader."""
        return self._hass.bus.async_listen(EVENT, self._on_event)

    @callback
    def on_half_hour(self) -> None:
        """Tell the app that the reader is there; it is awake now anyway."""
        self._is_unknown = False
        if self._heard_at and dt_util.utcnow() - self._heard_at <= STILL_THERE:
            self._ask("tick")

    @callback
    def _on_event(self, event: Event) -> None:
        reader, reason = event.data.get("reader"), event.data.get("reason")
        # A phone can send any event, but only in the name of its user.
        if event.context.user_id or reason not in _REASONS:
            return
        if not isinstance(reader, str) or not _READER.fullmatch(reader):
            return
        self._reader, self._heard_at = reader, dt_util.utcnow()
        self._ask(reason)

    @callback
    def _ask(self, reason: str) -> None:
        if self._is_unknown:
            return
        self._reasons.add(reason)
        if not self._is_working:
            self._is_working = True
            self._run(self._work(), "basket")

    async def _work(self) -> None:
        try:
            while reasons := self._reasons:
                self._reasons = set()
                if state := await self._state():
                    await self._pass_on(state, reasons)
        finally:
            self._is_working = False

    async def _state(self) -> State | None:
        """Ask the reader; None if it does not answer. Its next event asks again."""
        action = self._action(ACTION_STATE)
        if not action:
            return None
        try:
            data = await self._hass.services.async_call(
                "esphome", action, blocking=True, return_response=True
            )
        except HomeAssistantError, TimeoutError:
            return None
        return _read(data)

    async def _pass_on(self, state: State, reasons: set[str]) -> None:
        # Only what the app has not confirmed. A stay it knows is no news, however often it is told,
        # and that the reader is there says nothing about when something came.
        is_tick = reasons == {"tick"}
        stays = [*state.left, *state.tags]
        arrivals = [
            stay for stay in stays if not is_tick and not self._is_known(stay)
        ]
        tags = {stay.tag for stay in state.tags}
        near = state.near if "near" in reasons else []
        is_news = (
            arrivals
            or near
            or "tick" in reasons
            or state.trouble != self._known_trouble
            or (state.complete and tags != self._known_tags)
        )
        if not is_news:
            return
        status, data = await self._call(
            {
                "tags": sorted(tags),
                "seen": state.seen,
                "arrivals": [
                    {
                        "tag": stay.tag,
                        "beganAt": stay.since.isoformat(),
                        "isSure": stay.is_sure,
                        "leftAt": stay.left and stay.left.isoformat(),
                    }
                    for stay in arrivals
                ],
                "near": [
                    {"tag": stay.tag, "cameAt": stay.since.isoformat()} for stay in near
                ],
                "complete": state.complete,
                "learning": state.learning,
                "trouble": state.trouble,
                "heardAt": state.heard_at.isoformat(),
            }
        )
        if status == 404:
            self._is_unknown = True
            self._reasons = set()
        if status != 200:
            # The next report still differs from what the app knows.
            return
        self._known_trouble = state.trouble
        if state.complete:
            self._known_tags = tags
        self._known_stays = [
            stay for stay in stays if stay in arrivals or self._is_known(stay)
        ]
        await self._tell_reader(data)

    def _is_known(self, stay: Stay) -> bool:
        # That it has left is news once more.
        return any(
            known.tag == stay.tag
            and (known.left is None) == (stay.left is None)
            and abs(stay.since - known.since) < SAME_STAY
            for known in self._known_stays
        )

    async def _tell_reader(self, data: dict[str, Any]) -> None:
        """Pass on what became of a tag, for the light."""
        state, seconds = data.get("state"), data.get("seconds")
        if state not in _STATES or type(seconds) is not int:
            return
        if action := self._action(ACTION_ANSWER):
            await self._hass.services.async_call(
                "esphome", action, {"zustand": state, "sekunden": seconds}
            )

    def _action(self, name: str) -> str | None:
        """Name one of its actions; None if the reader does not offer it now."""
        if not self._reader:
            return None
        action = f"{self._reader.replace('-', '_')}{name}"
        return action if self._hass.services.has_service("esphome", action) else None


def _read(data: object) -> State | None:
    """Read the answer of the reader; None if it is not from this firmware."""
    if not isinstance(data, dict):
        return None
    now = dt_util.utcnow()
    tags, near = _stays(data.get("tags"), now), _stays(data.get("near"), now)
    left = _stays(data.get("left"), now, has_left=True)
    seen, trouble = data.get("seen"), data.get("trouble")
    if tags is None or near is None or left is None:
        return None
    if trouble not in ("", *_TROUBLES):
        return None
    if not isinstance(seen, list) or len(seen) > MAX_TAGS or not all(map(_is_tag, seen)):
        return None
    return State(
        tags,
        left,
        seen,
        near,
        data.get("complete") is True,
        data.get("learning") is True,
        trouble or None,
        now,
    )


def _is_tag(value: object) -> bool:
    return isinstance(value, str) and bool(_TAG.fullmatch(value))


def _is_age(value: object) -> bool:
    return type(value) is int and 0 <= value <= MAX_AGE_S


def _stays(
    value: object, now: datetime, *, has_left: bool = False
) -> list[Stay] | None:
    if not isinstance(value, list) or len(value) > (MAX_LEFT if has_left else MAX_TAGS):
        return None
    stays = []
    for one in value:
        if not isinstance(one, dict) or not _is_tag(one.get("tag")):
            return None
        age, gone = one.get("age"), one.get("gone")
        if not _is_age(age) or (has_left and not (_is_age(gone) and gone <= age)):
            return None
        stays.append(
            Stay(
                one["tag"],
                now - timedelta(seconds=age),
                one.get("sure") is True,
                now - timedelta(seconds=gone) if has_left else None,
            )
        )
    return stays
