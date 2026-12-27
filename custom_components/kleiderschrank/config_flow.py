"""The dialog: first the pairing code, then the devices."""

from collections.abc import Mapping
from typing import Any, override

import probatio
from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigFlow,
    ConfigFlowResult,
)
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.helpers.selector import (
    DeviceSelector,
    DeviceSelectorConfig,
    EntitySelector,
    EntitySelectorConfig,
    StateSelector,
    StateSelectorConfig,
    TextSelector,
    TimeSelector,
)

from . import api, phone, readings
from .const import (
    CONF_CALENDARS,
    CONF_MORNING,
    CONF_ORIGIN,
    CONF_PHONE,
    CONF_TOKEN,
    CONF_WASHER,
    CONF_WASHER_DONE,
    CONF_WEATHER,
    DOMAIN,
)

CONF_CODE = "code"
EXAMPLE = {"example": "https://example.vercel.app#K7QM-2XRD"}
CODE_SCHEMA = probatio.Schema({probatio.Required(CONF_CODE): TextSelector()})
WASHER_DOMAINS = [
    "sensor",
    "binary_sensor",
    "input_boolean",
    "input_select",
    "input_text",
    "select",
    "switch",
]
DEVICES_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_WEATHER): EntitySelector(
            EntitySelectorConfig(domain="weather")
        ),
        probatio.Optional(CONF_CALENDARS): EntitySelector(
            EntitySelectorConfig(domain="calendar", multiple=True)
        ),
        probatio.Required(CONF_PHONE): DeviceSelector(
            DeviceSelectorConfig(integration="mobile_app")
        ),
        probatio.Optional(CONF_MORNING): TimeSelector(),
        probatio.Optional(CONF_WASHER): EntitySelector(
            EntitySelectorConfig(domain=WASHER_DOMAINS)
        ),
    }
)


class KleiderschrankConfigFlow(ConfigFlow, domain=DOMAIN):
    """Sets up one person, changes the devices later, and renews a revoked connection."""

    VERSION = 1

    def __init__(self) -> None:
        """Start without a pairing."""
        self._pairing: api.Pairing | None = None
        self._options: dict[str, Any] = {}

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Redeem the pairing code."""
        errors = await self._async_pair(user_input)
        if self._pairing is None:
            return self.async_show_form(
                step_id="user",
                data_schema=CODE_SCHEMA,
                errors=errors,
                description_placeholders=EXAMPLE,
            )
        # The code is used up now. A dialog left open earlier must not make this one useless.
        await self.async_set_unique_id(self._pairing.person, raise_on_progress=False)
        self._abort_if_unique_id_configured(updates=self._access())
        return await self.async_step_devices()

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """The app does not accept the token any more."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Redeem a new pairing code of the same person."""
        entry = self._get_reauth_entry()
        errors = await self._async_pair(user_input)
        if self._pairing is None:
            return self.async_show_form(
                step_id="reauth_confirm",
                data_schema=CODE_SCHEMA,
                errors=errors,
                description_placeholders={**EXAMPLE, "name": entry.title},
            )
        await self.async_set_unique_id(self._pairing.person, raise_on_progress=False)
        self._abort_if_unique_id_mismatch(reason="wrong_person")
        return self.async_update_reload_and_abort(entry, data_updates=self._access())

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the devices; the connection stays."""
        return await self.async_step_devices()

    async def async_step_devices(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the devices."""
        errors = {} if user_input is None else self._check(user_input)
        if user_input is None or errors:
            suggested = user_input or self._suggested()
            return self.async_show_form(
                step_id="devices",
                data_schema=self.add_suggested_values_to_schema(
                    DEVICES_SCHEMA, suggested
                ),
                errors=errors,
            )
        self._options = user_input
        return (
            await self.async_step_washer()
            if CONF_WASHER in user_input
            else self._finish()
        )

    async def async_step_washer(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the state that means finished. A step of its own, as it depends on the entity."""
        washer = self._options[CONF_WASHER]
        errors = {}
        if user_input is not None:
            if user_input[CONF_WASHER_DONE].strip() not in (
                "",
                STATE_UNAVAILABLE,
                STATE_UNKNOWN,
            ):
                self._options = {**self._options, **user_input}
                return self._finish()
            errors[CONF_WASHER_DONE] = "no_state"
        known = self._suggested()
        config = StateSelectorConfig(
            entity_id=washer, hide_states=[STATE_UNAVAILABLE, STATE_UNKNOWN]
        )
        schema = probatio.Schema(
            {probatio.Required(CONF_WASHER_DONE): StateSelector(config)}
        )
        return self.async_show_form(
            step_id="washer",
            data_schema=self.add_suggested_values_to_schema(
                schema, known if known.get(CONF_WASHER) == washer else {}
            ),
            errors=errors,
        )

    async def _async_pair(self, user_input: dict[str, Any] | None) -> dict[str, str]:
        if user_input is not None:
            try:
                self._pairing = await api.pair(self.hass, user_input[CONF_CODE])
            except api.PairingError as error:
                return {"base": str(error)}
        return {}

    def _access(self) -> dict[str, str]:
        assert self._pairing
        return {CONF_ORIGIN: self._pairing.origin, CONF_TOKEN: self._pairing.token}

    def _suggested(self) -> Mapping[str, Any]:
        """Return the present settings, or what a household shares from those of someone else."""
        if self.source == SOURCE_RECONFIGURE:
            return self._get_reconfigure_entry().options
        shared = (CONF_WEATHER, CONF_WASHER, CONF_WASHER_DONE)
        for entry in self._async_current_entries():
            return {key: entry.options[key] for key in shared if key in entry.options}
        return {}

    def _check(self, chosen: dict[str, Any]) -> dict[str, str]:
        errors = {}
        weather = self.hass.states.get(chosen[CONF_WEATHER])
        if weather is None or weather.state == STATE_UNAVAILABLE:
            errors[CONF_WEATHER] = "weather_unavailable"
        elif not readings.forecast_kinds(self.hass, chosen[CONF_WEATHER]):
            errors[CONF_WEATHER] = "no_forecast"
        if phone.notify_action(self.hass, chosen[CONF_PHONE]) is None:
            errors[CONF_PHONE] = "no_notifications"
        return errors

    def _finish(self) -> ConfigFlowResult:
        if self.source == SOURCE_RECONFIGURE:
            return self.async_update_reload_and_abort(
                self._get_reconfigure_entry(), options=self._options
            )
        assert self._pairing
        return self.async_create_entry(
            title=self._pairing.name, data=self._access(), options=self._options
        )
