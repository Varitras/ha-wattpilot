"""Update entity: versions from onv/fwv, install via hub."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.wattpilot.descriptions import UPDATE_DESCRIPTIONS
from custom_components.wattpilot.hub import WattpilotHub
from custom_components.wattpilot.update import WattpilotUpdate

from .parity import assert_platform_parity

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .conftest import FakeWattpilot

ENTRY_ID = "entry1"


async def make_update(hass: HomeAssistant, charger: FakeWattpilot) -> WattpilotUpdate:
    hub = WattpilotHub(hass, ENTRY_ID, charger)  # type: ignore[arg-type]
    await hub.async_connect()
    hub.start_dispatch()  # required: pushes route through the hub's dispatch
    entity = WattpilotUpdate(hub, ENTRY_ID, UPDATE_DESCRIPTIONS[0])
    entity.hass = hass
    entity.entity_id = "update.test_firmware"
    await entity.async_added_to_hass()
    return entity


def test_update_parity_with_fork() -> None:
    assert_platform_parity("update", UPDATE_DESCRIPTIONS)


async def test_versions_from_properties(
    hass: HomeAssistant, fake_charger: FakeWattpilot
) -> None:
    fake_charger._properties["fwv"] = "42.5"
    fake_charger._properties["onv"] = "43.0"
    entity = await make_update(hass, fake_charger)
    assert entity.installed_version == "42.5"
    assert entity.latest_version == "43.0"
    assert isinstance(entity.latest_version, str)


async def test_version_list_uses_highest(
    hass: HomeAssistant, fake_charger: FakeWattpilot
) -> None:
    fake_charger._properties["fwv"] = "42.5"
    fake_charger._properties["onv"] = ["43.0", "42.9"]
    entity = await make_update(hass, fake_charger)
    assert entity.latest_version == "43.0"


async def test_version_list_skips_unparsable_entries(
    hass: HomeAssistant, fake_charger: FakeWattpilot
) -> None:
    """Unparsable entries are dropped from ranking, not a crash (see
    _newest_version's InvalidVersion handling in update.py)."""
    fake_charger._properties["fwv"] = "42.5"
    fake_charger._properties["onv"] = ["42.9", "not-a-version", "43.0"]
    entity = await make_update(hass, fake_charger)
    assert entity.latest_version == "43.0"


async def test_all_unparsable_versions_use_wire_order_fallback(
    hass: HomeAssistant, fake_charger: FakeWattpilot
) -> None:
    """When nothing parses, _newest_version falls back to raw_versions[0]
    instead of going blank (see update.py)."""
    fake_charger._properties["fwv"] = "42.5"
    fake_charger._properties["onv"] = ["alpha", "beta"]
    entity = await make_update(hass, fake_charger)
    assert entity.latest_version == "alpha"


async def test_empty_version_list_falls_back_to_installed(
    hass: HomeAssistant, fake_charger: FakeWattpilot
) -> None:
    fake_charger._properties["fwv"] = "42.5"
    fake_charger._properties["onv"] = []
    entity = await make_update(hass, fake_charger)
    assert entity.latest_version == "42.5"


async def test_unordered_version_list_display_and_install_agree(
    hass: HomeAssistant, fake_charger: FakeWattpilot
) -> None:
    """onv order on the wire is not guaranteed (see descriptions.py); the
    displayed latest_version and the version async_install(None) sends must
    still agree with each other regardless of wire order."""
    fake_charger._properties["fwv"] = "42.5"
    fake_charger._properties["onv"] = ["42.9", "43.0", "42.5"]
    entity = await make_update(hass, fake_charger)
    assert entity.latest_version == "43.0"
    await entity.async_install(version=None, backup=False)
    assert fake_charger.install_calls == ["43.0"]


@pytest.mark.parametrize(
    ("installed", "offered", "state"),
    [
        ("44.0-rc1-4-g065980e095", "44.0-rc1-4", "off"),
        ("44.0-rc1-4-g065980e095", "43.5", "off"),
        ("44.0-rc1-4-g065980e095", "44.0", "on"),
        ("44.0-rc1-4-g065980e095", "44.0-rc2", "on"),
        ("43.5", "44.0-rc1-4", "on"),
        ("43.5", "43.5", "off"),
        # Not a version: any other name may be an update.
        ("43.5", "unnamed build", "on"),
    ],
)
async def test_a_release_candidate_is_no_update_to_itself(
    hass: HomeAssistant,
    fake_charger: FakeWattpilot,
    installed: str,
    offered: str,
    state: str,
) -> None:
    """The installed release candidate carries a build hash the offered name
    lacks. The two could not be compared, which counts as an update."""
    fake_charger._properties["fwv"] = installed
    fake_charger._properties["onv"] = offered
    entity = await make_update(hass, fake_charger)
    assert entity.state == state


async def test_a_release_candidate_is_offered_and_installed_by_its_own_name(
    hass: HomeAssistant, fake_charger: FakeWattpilot
) -> None:
    offered = "44.0-rc1-4-g065980e095"
    fake_charger._properties["fwv"] = "43.4"
    fake_charger._properties["onv"] = ["43.5", offered]
    entity = await make_update(hass, fake_charger)
    assert entity.latest_version == offered
    await entity.async_install(version=None, backup=False)
    assert fake_charger.install_calls == [offered]


@pytest.mark.parametrize(
    ("installed", "offered"),
    [
        ("44.0-rc1-4-g065980e095", "44.0-rc1-4"),
        ("44.0-rc1-4-g065980e095", "43.5"),
        ("43.5", "43.4"),
    ],
)
async def test_installing_the_latest_never_goes_back(
    hass: HomeAssistant, fake_charger: FakeWattpilot, installed: str, offered: str
) -> None:
    """Without a version the action takes the newest one offered. That was
    sent although it was installed already, or older than the installed one.
    Naming the version still installs it."""
    fake_charger._properties["fwv"] = installed
    fake_charger._properties["onv"] = offered
    entity = await make_update(hass, fake_charger)
    with pytest.raises(ServiceValidationError) as raised:
        await entity.async_install(version=None, backup=False)
    assert raised.value.translation_key == "firmware_not_newer"
    assert fake_charger.install_calls == []

    await entity.async_install(version=offered, backup=False)
    assert fake_charger.install_calls == [offered]


async def test_a_name_that_is_no_version_can_still_be_installed(
    hass: HomeAssistant, fake_charger: FakeWattpilot
) -> None:
    fake_charger._properties["fwv"] = "43.5"
    fake_charger._properties["onv"] = "unnamed build"
    entity = await make_update(hass, fake_charger)
    await entity.async_install(version=None, backup=False)
    assert fake_charger.install_calls == ["unnamed build"]


async def test_install_calls_hub(
    hass: HomeAssistant, fake_charger: FakeWattpilot
) -> None:
    fake_charger._properties["fwv"] = "42.5"
    fake_charger._properties["onv"] = "43.0"
    entity = await make_update(hass, fake_charger)
    await entity.async_install(version=None, backup=False)
    assert fake_charger.install_calls == ["43.0"]


async def test_push_updates_latest_version(
    hass: HomeAssistant, fake_charger: FakeWattpilot
) -> None:
    """Cover the live-push path: start_dispatch() must actually be exercised
    by a push, not just called (see test_number.py's test_push_updates_native_value)."""
    entity = await make_update(hass, fake_charger)
    fake_charger.push("onv", "99.0")
    assert entity.latest_version == "99.0"


async def test_installed_version_reacts_to_its_own_push(
    hass: HomeAssistant, fake_charger: FakeWattpilot
) -> None:
    """
    installed_version comes from fwv, which moves on its own after an install
    completes -- with no onv push to carry it. The base entity subscribes only
    to onv, so without a dedicated fwv subscription the installed version would
    stay frozen at whatever it was when onv last changed.
    """
    fake_charger._properties["fwv"] = "42.5"
    fake_charger._properties["onv"] = "43.0"
    entity = await make_update(hass, fake_charger)
    assert entity.installed_version == "42.5"

    fake_charger.push("fwv", "43.0")
    assert entity.installed_version == "43.0"


# What a charger could send instead of a version string. Home Assistant
# compares versions through a cache, and an unhashable one raised there, so
# the entity was never added.
ODD_VERSIONS = {
    "object": {"v": "43.0"},
    "list_of_lists": [["43.0"]],
    "number": 43,
    "blank": " ",
    "blank_in_a_list": ["  "],
}


@pytest.mark.parametrize("kind", ODD_VERSIONS)
async def test_an_odd_available_version_falls_back_to_the_installed_one(
    hass: HomeAssistant, fake_charger: FakeWattpilot, kind: str
) -> None:
    fake_charger._properties["fwv"] = "42.5"
    fake_charger._properties["onv"] = ODD_VERSIONS[kind]
    entity = await make_update(hass, fake_charger)
    assert entity.latest_version == "42.5"
    assert entity.state is not None
    with pytest.raises(ServiceValidationError):
        await entity.async_install(version=None, backup=False)
    assert fake_charger.install_calls == [], "it would have been written to the charger"


@pytest.mark.parametrize("kind", ODD_VERSIONS)
async def test_an_odd_installed_version_is_unknown(
    hass: HomeAssistant, fake_charger: FakeWattpilot, kind: str
) -> None:
    fake_charger._properties["fwv"] = ODD_VERSIONS[kind]
    fake_charger._properties["onv"] = "43.0"
    entity = await make_update(hass, fake_charger)
    assert entity.installed_version is None
    fake_charger.push("fwv", ODD_VERSIONS[kind])
    assert entity.installed_version is None


@pytest.mark.parametrize(
    ("offered", "version"),
    [(["43.0"], "43.1"), ([], "43.1"), ([], None), (None, None)],
)
async def test_a_version_the_charger_does_not_offer_is_refused(
    hass: HomeAssistant,
    fake_charger: FakeWattpilot,
    offered: list[str] | None,
    version: str | None,
) -> None:
    """A typo in an action or automation sent whatever it named to the
    charger as the version to install; with nothing on offer, a request for
    the latest one sent the installed version."""
    fake_charger._properties["fwv"] = "42.5"
    if offered is None:
        del fake_charger._properties["onv"]
    else:
        fake_charger._properties["onv"] = offered
    entity = await make_update(hass, fake_charger)
    with pytest.raises(ServiceValidationError) as raised:
        await entity.async_install(version=version, backup=False)
    assert raised.value.translation_key == "firmware_not_offered"
    assert fake_charger.install_calls == []
