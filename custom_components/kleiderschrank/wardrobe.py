"""What happens for one person: by the clock, after a tap and after the laundry.

Everything runs in tasks of its own, so that nobody waits for anybody.
"""

import asyncio
import re
from collections.abc import Coroutine
from datetime import datetime
from typing import Any, NamedTuple, TypeIs

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import (
    CoreState,
    Event,
    EventStateChangedData,
    HomeAssistant,
    callback,
)
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_change,
)
from homeassistant.util import dt as dt_util

from . import api, phone, readings
from .const import (
    CONF_CALENDARS,
    CONF_MORNING,
    CONF_ORIGIN,
    CONF_PHONE,
    CONF_WASHER,
    CONF_WASHER_DONE,
    CONF_WEATHER,
    DOMAIN,
    LOGGER,
)

type WardrobeEntry = ConfigEntry[Wardrobe]

# The suggestion waits no longer than this for weather and appointments.
CONTEXT_LIMIT = 90

TAG_SUGGESTION = "kleiderschrank-vorschlag"
TAG_LAUNDRY = "kleiderschrank-waesche"
UNCONFIRMED = "Keine Bestätigung erhalten. Bitte in der App nachsehen."

# What the companion app takes for a command if it is the whole message
_COMMAND = re.compile(r"TTS|[a-z]+(_[a-z]+)+")
_UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
_ACTION = re.compile(
    rf"KS_(WEAR|LAST|NEXT|YES|NO)_([0-9]{{1,16}})_([0-9A-Za-z]+)_({_UUID})"
)


class Report(NamedTuple):
    """What was sent; a part that could not be read is None."""

    status: int = 0
    hours: int | None = None
    days: int | None = None
    events: int | None = None


class Tap(NamedTuple):
    """A button of a notification. Its id is KS_<button>_<time>_<config entry>_<id from the app>.

    Button and time are unique per notification of a person and serve as the key of the event.
    LAST is "Zieh ich an" without "Was anderes" beside it.
    """

    button: str
    time: str
    entry_id: str
    subject: str

    @property
    def key(self) -> str:
        """Return the key under which the app books this tap once."""
        return f"KS_{self.button}_{self.time}"

    def action(self, title: str) -> dict[str, str]:
        """Return the button for the notification."""
        return {"action": f"{self.key}_{self.entry_id}_{self.subject}", "title": title}


def parse_tap(action: object) -> Tap | None:
    """Read the id of a button; None if it is not one of this integration."""
    match = _ACTION.fullmatch(action) if isinstance(action, str) else None
    return Tap(*match.groups()) if match else None


def issue_id(key: str, entry: WardrobeEntry) -> str:
    """Return the id of the repair for a missing device."""
    return f"{key}_missing_{entry.entry_id}"


def explain(status: int) -> str:
    """Say what a status other than 200 means."""
    known = {
        0: "Keine brauchbare Antwort von der App.",
        403: "Der Schutz der App hat Home Assistant abgewiesen. "
        "Bei Vercel fehlt die Firewall-Regel für /api/ha/.",
        401: "Die Verbindung gilt nicht mehr. Bitte mit einem neuen Kopplungscode erneuern.",
        404: "Unter dieser Adresse antwortet nicht die App.",
        429: "Zu viele Aufrufe oder Fehlversuche. Nach spätestens einer Stunde geht es wieder.",
    }
    other = (
        "Fehler in der App."
        if status >= 500
        else "App und Integration passen nicht zusammen."
    )
    return known.get(status, other)


class Wardrobe:
    """The connection of one person."""

    def __init__(self, hass: HomeAssistant, entry: WardrobeEntry) -> None:
        """Read the settings; a change of them loads the entry again."""
        self.hass = hass
        self.entry = entry
        self.weather: str = entry.options[CONF_WEATHER]
        self.calendars: list[str] = entry.options.get(CONF_CALENDARS) or []
        self.phone: str = entry.options[CONF_PHONE]
        self.morning = dt_util.parse_time(entry.options.get(CONF_MORNING) or "")
        self.washer: str | None = entry.options.get(CONF_WASHER)
        # For the diagnostics
        self.last_status: dict[str, int] = {}
        self.last_report: Report | None = None

    @callback
    def start(self) -> None:
        """Listen until the entry is unloaded."""
        self.check_devices()
        stop = self.entry.async_on_unload
        # Everyone at the same time: the database of the app then wakes up only once.
        stop(
            async_track_time_change(
                self.hass, self._on_half_hour, minute=[0, 30], second=0
            )
        )
        if at := self.morning:
            stop(
                async_track_time_change(
                    self.hass,
                    self._on_morning,
                    hour=at.hour,
                    minute=at.minute,
                    second=0,
                )
            )
        if self.washer:
            stop(
                async_track_state_change_event(self.hass, self.washer, self._on_washer)
            )
        stop(
            self.hass.bus.async_listen(
                "mobile_app_notification_action", self._on_action
            )
        )

    def _run(self, work: Coroutine[Any, Any, Any], name: str) -> asyncio.Task[Any]:
        async def guarded() -> None:
            try:
                await work
            except Exception as error:  # noqa: BLE001 - its text could be private
                LOGGER.error(
                    "%s: %s abgebrochen: %s",
                    self.entry.entry_id,
                    name,
                    type(error).__name__,
                )

        return self.entry.async_create_background_task(
            self.hass, guarded(), f"kleiderschrank {name}"
        )

    @callback
    def _on_half_hour(self, now: datetime) -> None:
        at = self.morning
        # The suggestion at this minute sends them itself.
        if not at or (at.hour, at.minute) != (now.hour, now.minute):
            self._run(self.send_context(), "context")

    @callback
    def _on_morning(self, now: datetime) -> None:
        self._run(self._send_context_and_suggestion(), "morning")

    @callback
    def _on_washer(self, event: Event[EventStateChangedData]) -> None:
        old, new = event.data["old_state"], event.data["new_state"]
        # After a restart the entity appears without a previous state.
        if (
            old is None
            or new is None
            or old.state in (new.state, STATE_UNAVAILABLE, STATE_UNKNOWN)
        ):
            return
        if new.state == self.entry.options.get(CONF_WASHER_DONE):
            self._run(self.ask_about_laundry(), "laundry")

    @callback
    def _on_action(self, event: Event) -> None:
        tap = parse_tap(event.data.get("action"))
        if tap is None or tap.entry_id != self.entry.entry_id:
            return
        # Every phone can send any event, but only in the name of its own user.
        sender = event.context.user_id
        if sender and sender != phone.owner(self.hass, self.phone):
            LOGGER.warning("Antwort von einem fremden Handy nicht beachtet")
            return
        is_laundry = tap.button in ("YES", "NO")
        self._run(
            self.answer_laundry(tap) if is_laundry else self.answer_suggestion(tap),
            "tap",
        )

    @callback
    def check_devices(self) -> None:
        """Report a phone or a weather entity that does not exist any more as a repair."""
        # While Home Assistant is starting, much is not there yet.
        if self.hass.state is not CoreState.running:
            return
        exists = {
            CONF_PHONE: phone.exists(self.hass, self.phone),
            CONF_WEATHER: self.hass.states.get(self.weather) is not None,
        }
        for key, is_there in exists.items():
            if is_there:
                ir.async_delete_issue(self.hass, DOMAIN, issue_id(key, self.entry))
                continue
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id(key, self.entry),
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=f"{key}_missing",
                translation_placeholders={"name": self.entry.title},
            )

    async def _send_context_and_suggestion(self) -> None:
        # Neither an error nor a slow calendar stops the suggestion.
        await asyncio.wait(
            {self._run(self.send_context(), "context")}, timeout=CONTEXT_LIMIT
        )
        await self.suggest()

    async def send_context(self) -> Report:
        """Send weather and appointments in one message; a part that is not readable is left out."""
        self.check_devices()
        weather, (events, failed) = await asyncio.gather(
            readings.read_weather(self.hass, self.weather),
            readings.read_events(self.hass, self.calendars),
        )
        if failed:
            LOGGER.warning(
                "%s: %d von %d Kalendern nicht lesbar, es werden keine Termine gesendet",
                self.entry.entry_id,
                failed,
                len(self.calendars),
            )
        body: dict[str, Any] = {}
        if weather is not None:
            body["weather"] = weather
        if events is not None:
            body["events"] = events
        status = 0
        if body:
            status = (
                await self._call("context", {**body, "key": f"lage-{_millis()}"})
            ).status
        else:
            LOGGER.warning(
                "%s: Weder Wetter noch Termine waren lesbar, nichts gesendet",
                self.entry.entry_id,
            )
        self.last_report = Report(
            status,
            len(weather["hours"]) if weather else None,
            len(weather["days"]) if weather else None,
            None if events is None else len(events),
        )
        return self.last_report

    async def suggest(self) -> None:
        """Ask for the suggestion of today and show it."""
        body = {"key": f"vorschlag-{_millis()}", "day": "today"}
        status, data = await self._call("suggestion", body)
        if status == 200 and await self._show(data):
            return
        reason = (
            f"Die App meldet Fehler {status}."
            if 200 < status < 500
            else "Die App ist gerade nicht erreichbar."
        )
        await self._notify(
            "Kleiderschrank", f"Heute kein Vorschlag. {reason}", TAG_SUGGESTION
        )

    async def answer_suggestion(self, tap: Tap) -> None:
        """Book a suggestion or fetch another one, and show the result in place of the old one."""
        action = "next" if tap.button == "NEXT" else "wear"
        body = {"key": tap.key, "suggestionId": tap.subject, "action": action}
        status, data = await self._call("answer", body)
        if status == 200 and await self._show(data):
            return
        # The same ids as before: a second tap repeats the same event with the same key.
        buttons = self._outfit_buttons(
            tap.time, tap.subject, is_last=tap.button == "LAST"
        )
        await self._notify("Kleiderschrank", UNCONFIRMED, TAG_SUGGESTION, buttons)

    async def ask_about_laundry(self) -> None:
        """The machine has finished: ask whether that was the basket of this person."""
        body = {"key": f"waschmaschine-{_millis()}", "event": "done"}
        status, data = await self._call("washer", body)
        wash, message = data.get("wash"), _message(data)
        if (
            status != 200
            or data.get("ask") is not True
            or not _is_id(wash)
            or not message
        ):
            return
        buttons = self._laundry_buttons(str(_millis()), wash)
        await self._notify("Waschmaschine fertig", message, TAG_LAUNDRY, buttons)

    async def answer_laundry(self, tap: Tap) -> None:
        """Pass on the answer. No changes nothing and is not confirmed."""
        is_yes = tap.button == "YES"
        body = {"key": tap.key, "wash": tap.subject, "confirm": is_yes}
        status, data = await self._call("washer", body)
        if not is_yes:
            return
        message = _message(data) if status == 200 else None
        buttons = [] if message else self._laundry_buttons(tap.time, tap.subject)
        await self._notify("Wäsche", message or UNCONFIRMED, TAG_LAUNDRY, buttons)

    async def _call(self, path: str, body: dict[str, Any]) -> api.Answer:
        answer = await api.call(self.hass, self.entry.data, path, body)
        self.last_status[path] = answer.status
        if answer.status != 200:
            LOGGER.warning(
                "%s: Aufruf %s fehlgeschlagen, Status %s. %s",
                self.entry.entry_id,
                path,
                answer.status,
                explain(answer.status),
            )
        if answer.status == 401:
            self.entry.async_start_reauth(self.hass)
        return answer

    async def _show(self, data: dict[str, Any]) -> bool:
        """Show a suggestion; False if the answer is not one."""
        title, message = _text(data.get("title"), 200), _message(data)
        if not title or not message:
            return False
        # What has to be washed soon. Most answers have none.
        if laundry := _text(data.get("laundry")):
            message = f"{message}\n{laundry}"
        suggestion, state = data.get("id"), data.get("state")
        buttons = []
        if _is_id(suggestion) and state != "worn":
            buttons = self._outfit_buttons(
                str(_millis()), suggestion, is_last=state == "end"
            )
        await self._notify(
            title, message, TAG_SUGGESTION, buttons, data.get("imageUrl")
        )
        return True

    async def _notify(
        self,
        title: str,
        message: str,
        tag: str,
        buttons: list[dict[str, str]] | None = None,
        image: object = None,
    ) -> None:
        data: dict[str, Any] = {"tag": tag, "url": self.entry.data[CONF_ORIGIN]}
        if picture := picture_of(image, self.entry.data[CONF_ORIGIN]):
            data["image"] = picture
        if buttons:
            data["actions"] = buttons
        await phone.send(self.hass, self.phone, title, message, data)

    def _outfit_buttons(
        self, time: str, suggestion: str, *, is_last: bool
    ) -> list[dict[str, str]]:
        if is_last:
            return [self._tap("LAST", time, suggestion).action("Zieh ich an")]
        return [
            self._tap("WEAR", time, suggestion).action("Zieh ich an"),
            self._tap("NEXT", time, suggestion).action("Was anderes"),
        ]

    def _laundry_buttons(self, time: str, wash: str) -> list[dict[str, str]]:
        return [
            self._tap("YES", time, wash).action("Ja"),
            self._tap("NO", time, wash).action("Nein"),
        ]

    def _tap(self, button: str, time: str, subject: str) -> Tap:
        return Tap(button, time, self.entry.entry_id, subject)


def picture_of(address: object, origin: str) -> str | None:
    """Return the address of a picture, which the phone loads itself, if it leads to the app."""
    if not isinstance(address, str) or not re.fullmatch(r"[!-~]{1,2000}", address):
        return None
    return address if address.startswith(f"{origin}/") else None


def _millis() -> int:
    return int(dt_util.utcnow().timestamp() * 1000)


def _is_id(value: object) -> TypeIs[str]:
    return isinstance(value, str) and re.fullmatch(_UUID, value) is not None


def _message(data: dict[str, Any]) -> str | None:
    """Return the message of an answer, unless it is a command to the companion app."""
    message = _text(data.get("message"))
    return None if message and _COMMAND.fullmatch(message.strip()) else message


def _text(value: object, limit: int = 1000) -> str | None:
    """Return a text of the app for a notification, cut if it is too long."""
    if not isinstance(value, str) or not value.strip():
        return None
    return value if len(value) <= limit else f"{value[: limit - 1]}…"
