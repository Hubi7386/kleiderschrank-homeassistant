"""Two buttons per person: check the connection, and send the suggestion now."""

from typing import override

from homeassistant.components import persistent_notification
from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import phone, readings
from .const import DOMAIN, LOGGER
from .wardrobe import Report, Wardrobe, WardrobeEntry, explain


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WardrobeEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the buttons."""
    async_add_entities([CheckButton(entry), SuggestButton(entry)])


class WardrobeButton(ButtonEntity):
    """A button of one person."""

    _attr_has_entity_name = True

    def __init__(self, entry: WardrobeEntry) -> None:
        """Set the id and the device."""
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_{self._attr_translation_key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=f"Kleiderschrank {entry.title}",
            entry_type=DeviceEntryType.SERVICE,
        )


class CheckButton(WardrobeButton):
    """Sends weather and appointments now and says what arrived."""

    _attr_translation_key = "check"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @override
    async def async_press(self) -> None:
        """Show the result as a notification in Home Assistant."""
        wardrobe = self._entry.runtime_data
        try:
            text = _result(self.hass, wardrobe, await wardrobe.send_context())
        except Exception as error:  # noqa: BLE001 - whatever it is, say so
            kind = type(error).__name__
            LOGGER.error("%s: Prüfung abgebrochen: %s", self._entry.entry_id, kind)
            text = (
                f"**Die Prüfung wurde abgebrochen ({kind}).** "
                "Das ist ein Fehler der Integration, bitte melde ihn."
            )
        persistent_notification.async_create(
            self.hass,
            text,
            f"Kleiderschrank {self._entry.title}",
            f"{DOMAIN}_{self._entry.entry_id}",
        )


class SuggestButton(WardrobeButton):
    """Sends the suggestion of today to the phone."""

    _attr_translation_key = "suggest"

    @override
    async def async_press(self) -> None:
        """Ask the app; the result is on the phone."""
        await self._entry.runtime_data.suggest()


def _result(hass: HomeAssistant, wardrobe: Wardrobe, report: Report) -> str:
    nothing_read = report.hours is None and report.events is None
    if report.status == 200:
        lines = ["**Die Verbindung steht.**"]
    elif nothing_read:
        lines = ["**Es gab nichts zu senden.**"]
    else:
        lines = [
            f"**Die Verbindung klappt nicht (Status {report.status}).** {explain(report.status)}"
        ]

    if report.hours is None:
        lines.append("Wetter: nicht lesbar")
    else:
        lines.append(f"Wetter: {report.hours} Stunden, {report.days} Tage")

    if not wardrobe.calendars:
        lines.append("Termine: kein Kalender gewählt")
    elif report.events is None:
        names = ", ".join(readings.disturbed(hass, wardrobe.calendars))
        lines.append(
            f"Termine: nicht lesbar{f' ({names} fehlt oder ist gestört)' if names else ''}"
        )
    else:
        lines.append(f"Termine in den nächsten 7 Tagen: {report.events}")

    is_reachable = phone.notify_action(hass, wardrobe.phone) is not None
    lines.append(
        f"Handy: {'gefunden' if is_reachable else 'fehlt oder nimmt keine Mitteilungen an'}"
    )
    at = wardrobe.morning
    lines.append(f"Vorschlag am Morgen: {f'{at:%H:%M} Uhr' if at else 'keiner'}")
    return "\n\n".join(lines)
