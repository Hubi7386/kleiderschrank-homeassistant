"""What the Marketplace and Home Assistant ask of the files."""

import json
import re
import shutil
import struct
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import REPOSITORY
from homeassistant.components.marketplace.repositories.base import RepositoryManifest
from homeassistant.components.marketplace.repositories.integration import (
    IntegrationRepository,
)
from homeassistant.components.marketplace.utils.validate import (
    INTEGRATION_MANIFEST_VALUES,
    VALID_DOMAIN,
)
from homeassistant.core import HomeAssistant

SOURCE = REPOSITORY / "custom_components" / "kleiderschrank"


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def keys(value: object, path: str = "") -> set[str]:
    if not isinstance(value, dict):
        return {path}
    return {
        key for name, inner in value.items() for key in keys(inner, f"{path}.{name}")
    }


def test_manifests() -> None:
    manifest = read(SOURCE / "manifest.json")
    assert VALID_DOMAIN.match(manifest["domain"])
    assert manifest["domain"] == SOURCE.name
    for key, check in INTEGRATION_MANIFEST_VALUES.items():
        assert check(manifest[key]) == manifest[key]
    hacs = read(REPOSITORY / "hacs.json")
    # Everything in it is known and valid.
    assert RepositoryManifest.from_dict(hacs).manifest == hacs
    assert [
        path.name
        for path in SOURCE.parent.iterdir()
        if path.is_dir() and path.name[0] != "_"
    ] == [SOURCE.name]


def test_no_placeholder_is_left() -> None:
    word = "OWN" + "ER"
    found = [
        str(path.relative_to(REPOSITORY))
        for path in REPOSITORY.rglob("*")
        if path.is_file()
        and not {".git", ".venv", "__pycache__"} & set(path.parts)
        and word.encode() in path.read_bytes()
    ]
    assert found == []


def test_translations_are_complete() -> None:
    english = read(SOURCE / "translations" / "en.json")
    assert read(SOURCE / "strings.json") == english
    assert keys(read(SOURCE / "translations" / "de.json")) == keys(english)


@pytest.mark.parametrize(("name", "size"), [("icon.png", 256), ("icon@2x.png", 512)])
def test_icon(name: str, size: int) -> None:
    data = (SOURCE / "brand" / name).read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack(">II", data[16:24]) == (size, size)


async def test_marketplace_installs_without_restart(
    bare_hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in [
        name for name in sys.modules if name.split(".")[0] == "custom_components"
    ]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setattr(
        sys, "path", [path for path in sys.path if path != str(REPOSITORY)]
    )
    config = Path(bare_hass.config.config_dir)
    marketplace = SimpleNamespace(
        hass=bare_hass,
        core=SimpleNamespace(config_path=str(config)),
        repositories=SimpleNamespace(list_installed=[]),
    )
    repository = IntegrationRepository(marketplace, "example/kleiderschrank")
    repository.data.id = "1"
    repository._use_integration_manifest(read(SOURCE / "manifest.json"))
    repository.content.path.local = repository.localpath
    assert repository.validate.success
    assert not await repository.async_replaces_built_in()

    shutil.copytree(SOURCE, config / "custom_components" / "kleiderschrank")
    await repository.async_check_written_content()
    await repository.async_post_installation()
    assert repository.pending_restart is False
    for name in [
        name for name in sys.modules if name.split(".")[0] == "custom_components"
    ]:
        monkeypatch.delitem(sys.modules, name)


def test_firmware_and_integration_speak_the_same_words() -> None:
    folder = REPOSITORY / "esphome"
    package = (folder / "waeschekorb.yaml").read_text(encoding="utf-8")
    code = (folder / "components" / "korbleser" / "korbleser.cpp").read_text()
    from custom_components.kleiderschrank import basket

    assert f'"{basket.EVENT}"' in code
    for action in (basket.ACTION_ANSWER, basket.ACTION_STATE):
        assert f"- action: {action.removeprefix('_')}\n" in package
    for name in ("tags", "left", "seen", "near", "complete", "learning", "trouble"):
        assert f'root["{name}"]' in code
    for name in ("tag", "age", "gone", "sure"):
        assert f'tag["{name}"]' in code
    for word in (*basket._TROUBLES, *basket._REASONS):
        assert f'"{word}"' in code


def test_firmware_does_not_start_again_by_itself() -> None:
    # It would forget what it has seen while nobody could be told.
    package = (REPOSITORY / "esphome" / "waeschekorb.yaml").read_text(encoding="utf-8")
    for part in ("wifi", "api"):
        block = re.search(rf"^{part}:\n((?:  .*\n)+)", package, re.MULTILINE)
        assert "  reboot_timeout: 0s\n" in block[1]


def test_firmware_puts_no_tag_into_an_event() -> None:
    code = (
        REPOSITORY / "esphome" / "components" / "korbleser" / "korbleser.cpp"
    ).read_text()
    events = re.findall(r"fire_homeassistant_event\((.*?)\);", code, re.DOTALL)
    assert len(events) == 1
    assert re.findall(r'\{"(\w+)"', events[0]) == ["reader", "reason"]


def test_firmware_keeps_nothing_private_and_opens_no_web_page() -> None:
    package = (REPOSITORY / "esphome" / "waeschekorb.yaml").read_text(encoding="utf-8")
    assert not re.search(
        r"^\s*(web_server|captive_portal|ap|ssid|password|key):", package, re.MULTILINE
    )
    # The integration is the only thing the Marketplace installs.
    assert not (SOURCE / "esphome").exists()
