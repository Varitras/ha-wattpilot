"""Diagnostics must never leak credentials or identifiers."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
from homeassistant.const import CONF_NAME

from custom_components.wattpilot import async_migrate_entry
from custom_components.wattpilot.const import (
    CONF_AWAITING_SERIAL,
    CONF_CONNECTION_TYPE,
    DOMAIN,
)
from custom_components.wattpilot.diagnostics import (
    TO_REDACT,
    async_get_config_entry_diagnostics,
)
from custom_components.wattpilot.redaction import (
    DROP_KEYS,
    MAC_RE,
    MAC_SENTINEL,
    UNEXPECTED_SHAPE,
    sanitize_snapshot,
)
from scripts.anonymize_probe import fixture_from

from .ha_helpers import MockConfigEntry
from .test_init import (
    V1_CLOUD_DATA,
    V1_LOCAL_DATA,
    V2_AWAITING_SERIAL,
    V2_LOCAL_DATA,
    setup_entry,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .conftest import FakeWattpilot


# Entry fields that identify nothing; every other field must be redacted.
ENTRY_FIELDS_KEPT = frozenset({CONF_CONNECTION_TYPE, CONF_AWAITING_SERIAL})


async def test_every_entry_field_has_a_redaction_decision(
    hass: HomeAssistant,
) -> None:
    """A fork entry gained a stored name, which went out in the clear while
    the same name was replaced among the properties.
    The shapes come from the writers themselves: the config flow's and the
    migration of both fork entry kinds."""
    shapes = [{**V2_LOCAL_DATA, CONF_NAME: "Wattpilot"}, V2_AWAITING_SERIAL]
    for v1_data in (V1_LOCAL_DATA, V1_CLOUD_DATA):
        entry = MockConfigEntry(domain=DOMAIN, data=v1_data, version=1)
        entry.add_to_hass(hass)
        assert await async_migrate_entry(hass, entry)
        shapes.append(dict(entry.data))

    fields = {field for shape in shapes for field in shape}

    assert fields - TO_REDACT - ENTRY_FIELDS_KEPT == set()


async def test_a_carried_over_device_name_is_not_in_the_diagnostics(
    hass: HomeAssistant, fake_charger: FakeWattpilot
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={**V1_LOCAL_DATA, "friendly_name": "Garage Example"},
        version=1,
        unique_id="192.168.1.50",
    )
    assert await setup_entry(hass, entry, fake_charger)

    dump = json.dumps(await async_get_config_entry_diagnostics(hass, entry))

    assert "Garage Example" not in dump


# Written out here on purpose, NOT derived from redaction.DROP_KEYS. Building
# the input from the very set under test made this check unfalsifiable:
# deleting an entry from DROP_KEYS deleted its own test case too, so the
# suite stayed green while that credential started flowing into diagnostics.
# Measured, not assumed -- dropping "ocppck" from DROP_KEYS left all three
# diagnostics tests passing.
CREDENTIAL_KEYS = frozenset(
    {
        "cak",  # cloud API key, live
        "faccak",  # ...and its factory-reset counterpart
        "wak",  # WiFi AP password, live
        "facwak",  # ...and its factory-reset counterpart
        "ocppck",  # OCPP client key
        "ocppcc",  # OCPP client certificate
        "ocppfu",  # OCPP backend URL (may embed basic-auth credentials)
        "ocppu",  # ...second OCPP URL, same reason
        "data",  # cloud URL carrying a per-device access token
        "dll",  # ...second cloud URL, same reason
        "wsl",  # WiFi roaming log: nearby SSIDs and MACs
        "ipw",  # 32-char hex value shaped like a hashed credential
    }
)


def test_diagnostics_drops_every_credential_key() -> None:
    """Not one of the keys above may survive into diagnostics' output."""
    snapshot = dict.fromkeys(CREDENTIAL_KEYS, "sentinel-value")
    assert sanitize_snapshot(snapshot) == {}


def test_credential_key_list_matches_drop_keys() -> None:
    """
    The two lists must agree, and disagreeing is a decision, not a detail.

    A key added to DROP_KEYS without a line above goes unverified; a key
    that leaves DROP_KEYS while still listed above is a leak. Either way a
    human has to look, which is exactly what deriving one from the other
    prevented.
    """
    assert CREDENTIAL_KEYS == DROP_KEYS


# Realistic raw values the real firmware reports before anonymization -- what
# scripts/anonymize_probe.py scrubs before tests/fixtures/device_properties.json
# is ever committed. The committed fixture is therefore already clean and
# cannot exercise "does redaction actually scrub raw data"; these are layered
# onto the real fixture's property shape (same keys, same structure) instead.
RAW_SSID = "Mueller_Family_5G"
RAW_NEIGHBOR_SSID = "Neighbor_Wifi"
RAW_BSSID = "AA:BB:CC:DD:EE:01"
RAW_NEIGHBOR_BSSID = "AA:BB:CC:DD:EE:02"
RAW_MAC = "12:34:56:78:9A:BC"
# Hyphen-separated MAC: some fields carry this form, and it must be scrubbed
# just like the colon form -- caught only by MAC_RE, no key-name list covers it.
RAW_DASH_MAC = "DE-AD-BE-EF-00-99"
RAW_IP = "203.0.113.42"
RAW_NETWORK_OVERRIDES: dict[str, Any] = {
    # MAC-shaped strings not covered by any key-name list, only by MAC_RE.
    "maca": RAW_MAC,
    "macs": RAW_MAC,
    "abm": RAW_MAC,
    "dbm": RAW_MAC,
    "wcb": RAW_MAC,
    "macd": RAW_DASH_MAC,
    "wpb": [RAW_MAC],
    "dns": {"dns0": RAW_IP, "dns1": "8.8.8.8", "dns2": ""},
    "wifis": [
        {
            "ssid": RAW_SSID,
            "key": True,
            "useStaticIp": True,
            "staticIp": RAW_IP,
            "staticGateway": "203.0.113.1",
            "staticSubnet": "255.255.255.0",
            "staticDns0": RAW_IP,
        }
    ],
    "scan": [
        {"ssid": RAW_SSID, "bssid": RAW_BSSID, "rssi": -55, "channel": 6},
        {
            "ssid": RAW_NEIGHBOR_SSID,
            "bssid": RAW_NEIGHBOR_BSSID,
            "rssi": -80,
            "channel": 11,
        },
    ],
}


async def test_diagnostics_redact_sensitive_data(
    hass: HomeAssistant, fake_charger: FakeWattpilot
) -> None:
    # all_properties is a copy-returning property (see conftest.py); seed the
    # backing dict directly so the value actually reaches hub.properties.
    fake_charger._properties["cak"] = "SECRET_CLOUD_KEY_123"
    fake_charger._properties.update(RAW_NETWORK_OVERRIDES)
    entry = MockConfigEntry(
        domain=DOMAIN, data=V2_LOCAL_DATA, version=2, unique_id="123456"
    )
    assert await setup_entry(hass, entry, fake_charger)
    result = await async_get_config_entry_diagnostics(hass, entry)
    dump = json.dumps(result)

    assert "SECRET_CLOUD_KEY_123" not in dump
    assert "secret" not in dump  # the password
    assert result["properties"]["amp"] == fake_charger.all_properties["amp"]
    assert result["device"]["firmware"] == "42.5"

    # No MAC-shaped string survives anywhere in the serialized output --
    # generic, so it does not depend on which key happened to hold it.
    assert MAC_RE.search(dump) is None
    for raw_value in (
        RAW_SSID,
        RAW_NEIGHBOR_SSID,
        RAW_BSSID,
        RAW_NEIGHBOR_BSSID,
        RAW_MAC,
        RAW_DASH_MAC,
        RAW_IP,
        "8.8.8.8",
    ):
        assert raw_value not in dump, f"{raw_value!r} leaked into diagnostics"

    # dns/wifis/scan structures carry no original addresses -- checked
    # structurally too, not just "the raw value is gone from the dump".
    properties = result["properties"]
    assert properties["dns"] == {"dns0": "192.0.2.1", "dns1": "192.0.2.1", "dns2": ""}
    assert all(wifi["ssid"] == "TestNet" for wifi in properties["wifis"])
    assert all(wifi["staticIp"] == "192.0.2.1" for wifi in properties["wifis"])
    assert all(scan["ssid"] == "TestNet" for scan in properties["scan"])
    assert all(scan["bssid"] == MAC_SENTINEL for scan in properties["scan"])


@pytest.mark.parametrize("sse", ["91234567", "87654321", "", None, "missing"])
async def test_the_serial_leaves_no_trace_whatever_the_status_says_it_is(
    hass: HomeAssistant, fake_charger: FakeWattpilot, sse: str | None
) -> None:
    """
    Users attach the download to public issues.

    The serial to look for came from the status alone: one that lacked it,
    or named another, left the charger's own in every text that quoted it.
    """
    # Not the 123456 of the fake: that is what a serial is replaced by.
    fake_charger.serial = "91234567"
    fake_charger._properties["sse"] = sse
    if sse == "missing":
        del fake_charger._properties["sse"]
    quoted = f"charger 91234567, reported as {sse}"
    fake_charger._properties["cci"] = {"message": quoted}
    fake_charger._properties["newKey"] = [{"text": quoted}]
    entry = MockConfigEntry(
        domain=DOMAIN, data=V2_LOCAL_DATA, version=2, unique_id="91234567"
    )
    assert await setup_entry(hass, entry, fake_charger)

    result = await async_get_config_entry_diagnostics(hass, entry)

    assert "91234567" not in json.dumps(result)
    assert "87654321" not in json.dumps(result)


@pytest.mark.parametrize(
    "properties",
    [
        {"newKey": {"91234567": "x"}},
        {"newKey": [{"peer 91234567": {"n": 1}}]},
        {"cci": {"91234567": "x"}},
        {"charger_91234567": 1},
        {"newKey": 91234567},
        {"newKey": [{"n": 91234567.0}]},
        {"cards": [{"name": "", "cardId": False, "energy": 91234567}]},
        {"cards": [{"name": "", "cardId": False, "energy": "91234567"}]},
        {"fwv": "43.5 (91234567)"},
        {"newKey": -91234567},
        {"sse": 87654321, "newKey": "charger 87654321"},
        {"sse": "87654321", "fwv": "43.5 (87654321)"},
    ],
)
async def test_the_serial_leaves_no_trace_outside_plain_text(
    hass: HomeAssistant, fake_charger: FakeWattpilot, properties: dict[str, Any]
) -> None:
    """Only text values were searched: a field name, a number, the firmware
    shown for the device and a chip's energy kept the serial."""
    fake_charger.serial = "91234567"
    fake_charger._properties.update(properties)
    entry = MockConfigEntry(
        domain=DOMAIN, data=V2_LOCAL_DATA, version=2, unique_id="91234567"
    )
    assert await setup_entry(hass, entry, fake_charger)

    exported = json.dumps(await async_get_config_entry_diagnostics(hass, entry))

    assert "91234567" not in exported
    assert "87654321" not in exported


def test_an_address_used_as_a_field_name_is_replaced() -> None:
    peers = {"10.1.2.3": 1, "AA:BB:CC:DD:EE:01": 2, "AA:BB:CC:DD:EE:02": 3}

    sanitized = sanitize_snapshot({"peers": peers})["peers"]

    exported = json.dumps(sanitized)
    assert "10.1.2.3" not in exported
    assert MAC_RE.search(exported) is None
    assert sorted(sanitized.values()) == [1, 2, 3], "no entry may get lost"


def test_a_replaced_field_name_never_takes_the_place_of_another() -> None:
    kept = {"123456": 2, "123456 #0": 3, "123456 #2": 4}

    peers = {"91234567": 1, **kept}
    sanitized = sanitize_snapshot({"peers": peers}, serial="91234567")["peers"]

    assert kept.items() <= sanitized.items()
    assert sorted(sanitized.values()) == [1, 2, 3, 4]


@pytest.mark.parametrize(
    "serial",
    ["00000000", "AB-1234", "²", "9" * 5000],
    ids=["zeros", "letters", "superscript", "endless"],
)
def test_an_odd_serial_neither_breaks_the_download_nor_a_reading(serial: str) -> None:
    """A serial of nothing but zeros turned every reading of 0 into a serial;
    one with letters or thousands of digits must not end the download."""
    readings = {"zero": 0, "current": 16, "endless": float("inf"), "power": 1.5}

    sanitized = sanitize_snapshot({"sse": serial, "x": readings}, serial=serial)

    assert sanitized["x"] == readings


def test_a_number_that_is_not_the_serial_is_kept() -> None:
    """A flag, a longer number and a fraction are readings. As a number, a
    serial loses its leading zeros and is still the serial."""
    readings = {"flag": True, "count": 1, "long": 1912345678, "part": 91.234567}

    assert sanitize_snapshot({"x": readings}, serial="91234567") == {"x": readings}
    assert sanitize_snapshot({"flag": True}, serial="1") == {"flag": True}
    assert sanitize_snapshot({"n": 1234567}, serial="01234567") == {"n": 123456}


def test_time_server_host_is_not_exposed() -> None:
    """`ts` is the configured NTP server. A public pool name is
    harmless, an internal hostname or private IP is not, and the redaction
    cannot tell them apart -- so it replaces the string.

    The second half pins why this is not a NET_FIELDS entry: `smd` carries a
    numeric `ts` of its own (a timestamp), and a name-based rule one level
    down would rewrite that too.
    """
    cleaned = sanitize_snapshot(
        {"ts": "ntp.internal.example", "smd": {"I1": 1.5, "ts": 2887121445}}
    )
    assert "internal" not in str(cleaned["ts"])
    assert cleaned["smd"]["ts"] == 2887121445


def test_unexpected_card_and_companion_shapes_are_safe() -> None:
    """The redaction is written for the shapes firmware 42.5
    sends. A different one must fail safe, not either way it did:

    - a card that is not a dict passed through untouched, so a bare string
      there stayed a card identifier;
    - `cci` that is not a dict hit an unconditional .update() and raised,
      which does not leak but breaks the whole diagnostics download -- the
      one thing a user needs when reporting a problem.
    """
    cleaned = sanitize_snapshot({"cards": ["OWNER-CARD-1234", {"name": "n"}]})
    assert "OWNER-CARD-1234" not in str(cleaned["cards"])

    for shape in (None, "unexpected", 42, []):
        assert sanitize_snapshot({"cci": shape}) is not None

    # The same boundary one level up: the outer `cards` value was iterated
    # without a check, so None or a number raised and a string was walked
    # character by character.
    for shape in (None, "OWNER-CARD-1234", 42, {}):
        cleaned = sanitize_snapshot({"cards": shape})
        assert cleaned["cards"] == UNEXPECTED_SHAPE


@pytest.mark.parametrize(
    ("field", "value"),
    [("log", "Garage, 12 Example Street"), ("wsm", "cannot join 'Example-Home'")],
)
def test_free_text_a_charger_may_fill_is_not_passed_on(field: str, value: str) -> None:
    """Empty on the reference device, but nothing bounds what goes in: a load
    group can be named after a place, a WiFi error can quote a network name."""
    sanitized = sanitize_snapshot({field: value})
    assert value not in json.dumps(sanitized)


# A Wattpilot Flex on Ethernet, shaped after the keys a Flex owner reported
# leaking; every value here is invented. The reference device reports none
# of these keys, so name-based rules alone never saw them.
FLEX_SNAPSHOT: dict[str, Any] = {
    "sse": "91234567",
    "hste": "Wattpilot-91234567",
    "esi": "192.168.178.40",
    "esg": "192.168.178.1",
    "ess": "255.255.255.0",
    "esd0": "192.168.178.1",
    "esd1": "",
    "dns": {
        "dns0": "192.168.178.1",
        "resolv": "nameserver 192.168.178.1\nsearch example-home.lan",
    },
    "cle": "connect to cloud failed via 192.168.178.40 (fe80::1c2b:3aff:fe4d:5e6f)",
    "c0n": "Alice Example",
    "c0i": True,
    "c0e": 1234.5,
    "c1n": "AB-CD 123",
    "c1i": True,
    "c1e": 99.0,
}
FLEX_IDENTIFIERS = (
    "91234567",
    "192.168.178",
    "fe80::1c2b",
    "example-home.lan",
    "Alice Example",
    "AB-CD 123",
)


def test_a_flex_on_ethernet_keeps_no_identifier_in_the_diagnostics() -> None:
    """Diagnostics passed every key nobody had named: the Ethernet hostname
    with the serial, the Ethernet addresses, resolv.conf, a cloud error
    quoting the charger's address and the ID chips' holder names."""
    exported = json.dumps(sanitize_snapshot(FLEX_SNAPSHOT))

    leaked = [value for value in FLEX_IDENTIFIERS if value in exported]
    assert not leaked, f"identifiers in the diagnostics: {leaked}"


def test_the_serial_is_replaced_also_where_sse_is_not_in_the_map() -> None:
    """A delta or a later chunk of the full status carries no `sse`, so a
    recording kept the serial a new key embedded."""
    sanitized = sanitize_snapshot({"newKey": "Wattpilot-91234567"}, serial="91234567")

    assert "91234567" not in json.dumps(sanitized)


def test_the_flex_chip_readings_survive_the_redaction() -> None:
    sanitized = sanitize_snapshot(FLEX_SNAPSHOT)

    assert sanitized["c0n"] == "Card 0"
    assert sanitized["c1n"] == "Card 1"
    assert (sanitized["c0i"], sanitized["c0e"]) == (True, 1234.5)
    assert sanitized["ess"] == "255.255.255.0", "a netmask names no network"


@pytest.mark.parametrize(
    "value",
    [
        "12:34:56",
        "43.5",
        "43.4-RC1 - BETA",
        "2026-10-09T10:00:00Z",
        "1.2.9",
        "::",
        "1.2.3.4.5",
    ],
)
def test_text_that_only_looks_like_an_address_is_kept(value: str) -> None:
    assert sanitize_snapshot({"fwv": value})["fwv"] == value


@pytest.mark.parametrize(
    ("text", "address"),
    [
        ("Connect to 10.1.2.3.", "10.1.2.3"),
        ("trying 10.1.2.3...", "10.1.2.3"),
        ("10.1.2.3. next", "10.1.2.3"),
        ("addr:fe80::1c2b:3aff:fe4d:5e6f", "fe80::1c2b"),
        ("inet6:2a01:4f8:c0c:1::1", "2a01:4f8"),
    ],
)
def test_an_address_at_the_edge_of_a_text_is_replaced(text: str, address: str) -> None:
    """A full stop after an IPv4 address, or a label glued to an IPv6 one,
    kept the address out of the net."""
    assert address not in sanitize_snapshot({"unknownKey": text})["unknownKey"]


@pytest.mark.parametrize("empty", ["", None])
def test_an_empty_value_is_not_replaced_by_a_real_looking_one(
    empty: str | None,
) -> None:
    """An empty car profile became "default", a value the charger had not
    sent. An empty value names nobody; it stays as it is."""
    assert sanitize_snapshot({"ct": empty, "sse": empty}) == {"ct": empty, "sse": empty}


@pytest.mark.parametrize("empty", ["", None])
def test_an_empty_time_server_companion_or_chip_name_stays_empty(
    empty: str | None,
) -> None:
    """The same rule on the paths with their own stand-ins: an unset time
    server became a configured one, an unpaired inverter a named device and
    an unnamed chip "Card 0"."""
    sanitized = sanitize_snapshot(
        {
            "ts": empty,
            "cci": {"id": empty, "label": empty, "commonName": empty, "model": "X"},
            "cards": [{"name": empty, "cardId": False, "energy": 0}],
        }
    )

    assert sanitized["ts"] == empty
    assert sanitized["cci"] == {
        "id": empty,
        "label": empty,
        "commonName": empty,
        "model": "X",
    }
    assert sanitized["cards"][0]["name"] == empty


@pytest.mark.parametrize(
    ("car_profile", "shown"),
    [
        ("default", "default"),
        ("SkodaEnyaq", "<known profile>"),
        ("", ""),
        (None, None),
        ("Some Car Model", "<unknown: str of 14 chars>"),
        ({"model": "x"}, "<unknown: dict of 1>"),
        (["x"], "<unknown: list of 1>"),
    ],
)
def test_the_car_profile_says_whether_it_was_known_not_which(
    car_profile: Any, shown: Any
) -> None:
    """A known profile names the owner's car, so it stays replaced; a value
    outside the list is what a report needs to see, by its shape (#25)."""
    assert sanitize_snapshot({"ct": car_profile})["ct"] == shown


@pytest.mark.parametrize(
    ("car_profile", "stand_in"),
    [
        ("SkodaEnyaq", "default"),
        ("My Car Name", "default"),
        ("default", "default"),
        ("", ""),
    ],
)
def test_the_fixture_keeps_a_car_profile_the_select_can_show(
    car_profile: str, stand_in: str
) -> None:
    """Diagnostics say <known profile> or <unknown: ...>, neither of which the
    select offers; a regenerated fixture took that over and the suite went
    red. The owner's car stays out either way."""
    assert fixture_from({"ct": car_profile, "sse": "123456"})["ct"] == stand_in
