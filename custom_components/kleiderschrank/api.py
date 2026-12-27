"""Calls the app. The only file that handles the token.

Nothing here logs a token, a body or the text of an error, which could quote either.
"""

import asyncio
import json
import re
from collections.abc import Mapping
from typing import Any, NamedTuple, TypeIs
from unicodedata import category

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from yarl import URL

from .const import CONF_ORIGIN, CONF_TOKEN, LOGGER

CALL_LIMIT = 20
RETRY_AFTER = 10
MAX_ANSWER_BYTES = 64 * 1024
MAX_NAME = 60

_CODE = re.compile(r"[A-Za-z0-9]{8}")
_TOKEN = re.compile(r"ks_[A-Za-z0-9_-]{16,200}")
_LOCAL = ("localhost", "127.0.0.1")


class Answer(NamedTuple):
    """An answer of the app. The status is 0 if there was no usable one."""

    status: int
    data: dict[str, Any]


class Pairing(NamedTuple):
    """What the app gives for a code."""

    origin: str
    token: str
    person: str
    name: str


class PairingError(Exception):
    """The message is the key of a translated error."""


def parse_code(text: str) -> tuple[str, str]:
    """Split `https://example.vercel.app#K7QM-2XRD` into the origin and the code."""
    address, _, code = text.strip().partition("#")
    code = code.replace("-", "")
    try:
        url = URL(address)
        origin = url.origin()
    except ValueError as error:
        raise PairingError("invalid_format") from error
    is_safe = url.scheme == "https" or (url.scheme == "http" and url.host in _LOCAL)
    # Nothing but an origin: no user, path or query.
    if not is_safe or url != origin.with_path("/") or not _CODE.fullmatch(code):
        raise PairingError("invalid_format")
    return str(origin), code


async def pair(hass: HomeAssistant, text: str) -> Pairing:
    """Redeem a pairing code. Not repeated, because a code works only once."""
    origin, code = parse_code(text)
    status, data = await _post(hass, f"{origin}/api/ha/pair", {"code": code})
    if status != 200:
        errors = {
            0: "cannot_connect",
            401: "invalid_code",
            403: "refused",
            429: "too_many_attempts",
        }
        raise PairingError(
            errors.get(status, "cannot_connect" if status >= 500 else "not_the_app")
        )
    token, person, name = (data.get(key) for key in ("token", "person", "name"))
    if not (_is_text(token) and _TOKEN.fullmatch(token)):
        raise PairingError("not_the_app")
    if not (_is_text(person) and _is_text(name)):
        raise PairingError("not_the_app")
    # Used as a title: one short line.
    name = " ".join(name.split())[:MAX_NAME]
    if not name or any(category(char) in ("Cc", "Cs") for char in name):
        raise PairingError("not_the_app")
    return Pairing(origin, token, person, name)


async def call(
    hass: HomeAssistant, access: Mapping[str, Any], path: str, body: dict[str, Any]
) -> Answer:
    """Call a route, at most twice with the same content: the app books a repeated key once."""
    url = f"{access[CONF_ORIGIN]}/api/ha/{path}"
    headers = {"Authorization": f"Bearer {access[CONF_TOKEN]}"}
    answer = await _post(hass, url, body, headers)
    if not 0 < answer.status < 500:
        await asyncio.sleep(RETRY_AFTER)
        answer = await _post(hass, url, body, headers)
    return answer


async def _post(
    hass: HomeAssistant,
    url: str,
    body: dict[str, Any],
    headers: dict[str, str] | None = None,
) -> Answer:
    raw = b""
    try:
        async with (
            asyncio.timeout(CALL_LIMIT),
            # A redirect could lead the token to another address.
            async_get_clientsession(hass).post(
                url, json=body, headers=headers, allow_redirects=False
            ) as response,
        ):
            status = response.status
            async for chunk in response.content.iter_chunked(8192):
                raw += chunk
                if len(raw) > MAX_ANSWER_BYTES:
                    return Answer(0, {})
    except (TimeoutError, aiohttp.ClientError, TypeError, ValueError) as error:
        # The last two: something in the body that is no JSON.
        LOGGER.debug("Aufruf ohne Antwort: %s", type(error).__name__)
        return Answer(0, {})
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        data = None
    # A page instead of JSON is not an answer of the app.
    is_usable = status >= 400 or (status == 200 and isinstance(data, dict))
    return Answer(status if is_usable else 0, data if isinstance(data, dict) else {})


def _is_text(value: object) -> TypeIs[str]:
    return isinstance(value, str) and 0 < len(value) <= 250
