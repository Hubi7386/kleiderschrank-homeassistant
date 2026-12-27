"""Sends notifications to the phone of one person."""

from typing import Any

from homeassistant.components.mobile_app.util import (
    get_notify_service,
    webhook_id_from_device_id,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .const import LOGGER


def notify_action(hass: HomeAssistant, device_id: str) -> str | None:
    """Return the name of the action below `notify`, looked up each time as it can be renamed."""
    try:
        webhook_id = webhook_id_from_device_id(hass, device_id)
        return get_notify_service(hass, webhook_id) if webhook_id else None
    except KeyError:
        # The companion app is not set up completely yet.
        return None


def exists(hass: HomeAssistant, device_id: str) -> bool:
    """Return whether the phone is still registered."""
    return dr.async_get(hass).async_get(device_id) is not None


def owner(hass: HomeAssistant, device_id: str) -> str | None:
    """Return the id of the user who is signed in on the phone."""
    webhook_id = webhook_id_from_device_id(hass, device_id)
    for entry in hass.config_entries.async_entries("mobile_app"):
        if webhook_id and entry.data.get("webhook_id") == webhook_id:
            return entry.data.get("user_id")
    return None


async def send(
    hass: HomeAssistant, device_id: str, title: str, message: str, data: dict[str, Any]
) -> None:
    """Show a notification. A new one replaces the old one with the same tag."""
    action = notify_action(hass, device_id)
    if action is None:
        LOGGER.warning("Das eingestellte Handy fehlt oder nimmt keine Mitteilungen an")
        return
    try:
        await hass.services.async_call(
            "notify",
            action,
            {"title": title, "message": message, "data": data},
            blocking=True,
        )
    except Exception as error:  # noqa: BLE001 - nothing may stop what comes after it
        LOGGER.warning("Mitteilung nicht gesendet: %s", type(error).__name__)
