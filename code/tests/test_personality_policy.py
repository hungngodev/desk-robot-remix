"""Host-only checks for optional personality policy, not physical qualification."""

import math
from decimal import Decimal

import pytest
from desk_robot.personality_policy import (
    expression_guidance,
    fleet_speech_elapsed,
    passive_interval,
    proactive_battery_claim_violates_receipt,
    profile_waits_beyond_fleet_floor,
)


@pytest.mark.parametrize(
    ("profile", "expected"),
    [("balanced", 120), ("curious", 120), ("dramatic", 150), ("calm", 180)],
)
def test_personality_passive_floor(profile, expected):
    assert passive_interval(profile, 120) == expected
    assert passive_interval(profile, 0) == 0
    assert passive_interval(profile, 30) >= 30


def test_personality_expression_keeps_physical_truth_contract():
    profiles = ("calm", "curious", "dramatic")
    prompts = [expression_guidance(profile) for profile in profiles]
    assert len(set(prompts)) == len(profiles)
    for prompt in prompts:
        assert (
            "Never alter reported battery percentages or cell voltage (millivolts), "
            "ToF ranges, safety faults"
        ) in prompt
        assert "stop acknowledgments, or tool results" in prompt
        assert "safety always takes priority" in prompt


@pytest.mark.parametrize(
    ("profile", "elapsed", "waits"),
    [("calm", 119, False), ("calm", 120, True), ("calm", 180, False),
     ("dramatic", 149, True), ("dramatic", 150, False), ("curious", 120, False)],
)
def test_extra_profile_wait_does_not_consume_common_floor(profile, elapsed, waits):
    assert profile_waits_beyond_fleet_floor(profile, elapsed=elapsed, base=120) is waits


@pytest.mark.parametrize("profile, multiplier", [
    ("balanced", 1.0), ("curious", 1.0), ("dramatic", 1.25), ("calm", 1.5),
])
def test_passive_floor_exact_limits(profile, multiplier):
    assert passive_interval(profile, 3600) == 3600 * multiplier
    assert passive_interval(profile, math.nextafter(0.0, math.inf)) > 0
    assert passive_interval(profile, 0) == 0
    assert not profile_waits_beyond_fleet_floor(profile, elapsed=0, base=0)


@pytest.mark.parametrize("base", [
    True, False, "120", None, math.nan, math.inf, -math.inf,
    math.nextafter(0.0, -math.inf), math.nextafter(3600.0, math.inf), 10**400,
])
def test_passive_floor_rejects_invalid_base(base):
    with pytest.raises(ValueError, match="Invalid personality base cooldown"):
        passive_interval("calm", base)


@pytest.mark.parametrize("profile, upper", [("calm", 180.0), ("dramatic", 150.0)])
def test_extra_wait_exact_float_boundaries(profile, upper):
    for elapsed, expected in [
        (math.nextafter(120.0, -math.inf), False), (120.0, True),
        (math.nextafter(120.0, math.inf), True),
        (math.nextafter(upper, -math.inf), True), (upper, False),
        (math.nextafter(upper, math.inf), False),
    ]:
        assert profile_waits_beyond_fleet_floor(profile, elapsed=elapsed, base=120) is expected


@pytest.mark.parametrize("elapsed", [
    None, math.nan, -math.inf, math.nextafter(0.0, -math.inf), -1.0,
    True, False, "120", 10**400, Decimal("Infinity"), Decimal("sNaN"),
])
def test_invalid_elapsed_defers_optional_activity(elapsed):
    assert profile_waits_beyond_fleet_floor("balanced", elapsed=elapsed, base=0)


@pytest.mark.parametrize("now,last", [
    (math.nan, 0), (math.inf, 0), (-math.inf, 0), (math.inf, -math.inf),
    (0, math.nan), (0, math.inf), (True, -math.inf), (1, False),
    (1, 2), (math.nextafter(1.0, -math.inf), 1), (10**400, 0),
    (1e308, -1e308), (1, Decimal("-Infinity")), (1, Decimal("sNaN")),
])
def test_invalid_or_regressing_fleet_clock_defers(now, last):
    elapsed = fleet_speech_elapsed(now, last)
    assert elapsed is None
    assert profile_waits_beyond_fleet_floor("calm", elapsed=elapsed, base=120)


def test_valid_fleet_clock_recovers_without_consuming_first_speech():
    assert fleet_speech_elapsed(0, -math.inf) == math.inf
    assert not profile_waits_beyond_fleet_floor("calm", elapsed=math.inf, base=120)
    assert fleet_speech_elapsed(100, 100) == 0
    assert fleet_speech_elapsed(99, 100) is None
    assert fleet_speech_elapsed(220, 100) == 120
    assert profile_waits_beyond_fleet_floor("calm", elapsed=120, base=120)
    assert fleet_speech_elapsed(280, 100) == 180
    assert not profile_waits_beyond_fleet_floor("calm", elapsed=180, base=120)


@pytest.mark.parametrize("profile", ["unknown", "CALM", " calm", None, True, 1, [], {}])
def test_invalid_profile_rejected_consistently(profile):
    with pytest.raises(ValueError, match="Invalid personality profile"):
        passive_interval(profile, 120)
    with pytest.raises(ValueError, match="Invalid personality profile"):
        expression_guidance(profile)
    with pytest.raises(ValueError, match="Invalid personality profile"):
        profile_waits_beyond_fleet_floor(profile, elapsed=math.inf, base=120)


def test_bounded_wait_elapsed_releases_calm_and_dramatic_after_peer_resets():
    assert profile_waits_beyond_fleet_floor("calm", elapsed=125, base=120, wait_elapsed=125)
    assert profile_waits_beyond_fleet_floor("calm", elapsed=125, base=120, wait_elapsed=179.9)
    assert not profile_waits_beyond_fleet_floor("calm", elapsed=125, base=120, wait_elapsed=180.0)
    assert not profile_waits_beyond_fleet_floor(
        "dramatic", elapsed=125, base=120, wait_elapsed=150.0,
    )
    for bad_wait in (math.nan, math.inf, -math.inf, -1.0, True, "180"):
        assert profile_waits_beyond_fleet_floor(
            "calm", elapsed=125, base=120, wait_elapsed=bad_wait,
        )


@pytest.mark.parametrize("claim", [
    "48% humidity", "forty eight percent RH", "48 percent relative humidity",
    "Humidity is 48%", "Relative humidity is forty-eight percent", "RH: 48 per cent",
    "Battery 48%, humidity 48%", "Humidity reads 48% and battery is 48%",
])
@pytest.mark.parametrize("rh", [None, 3200, -1, True, math.nan])
def test_explicit_humidity_never_borrows_battery(claim, rh):
    receipt = {"source": "authenticated_wroom_read_only_aux_status", "data": {
        "battery": {"percent": 48}, "sht41": {"rh_centi": rh},
    }}
    assert proactive_battery_claim_violates_receipt(claim, receipt)


@pytest.mark.parametrize("claim", [
    "Battery -48%", "Battery −48%", "Battery .48%", "Battery 1e-48%", "Cell -3.8 V",
    "Battery NaN%", "Battery inf%", "Cell 1e999 V", "Cell -infinity V",
    "Battery 1048%", "Battery 1,048%", "Battery 1 048%", "Battery − 48%",
    "Battery minus 48%", "Battery minus forty eight percent",
    "Battery one hundred and forty-eight percent", "Battery one point forty eight percent",
    "Cell 1,3800 mV", "Cell minus 3.8 V", "Cell 3.8 V, battery 1,048%",
])
def test_numeric_claim_cannot_be_reinterpreted(claim):
    receipt = {"source": "authenticated_wroom_read_only_aux_status", "data": {
        "fuel_gauge": {"soc_centi": 4800, "cell_mv": 3800},
    }}
    assert proactive_battery_claim_violates_receipt(claim, receipt)


@pytest.mark.parametrize("claim", ["100.5% battery", "100.5% humidity"])
def test_claim_must_be_in_physical_percent_range(claim):
    receipt = {"source": "authenticated_wroom_read_only_aux_status", "data": {
        "battery": {"percent": 100}, "sht41": {"rh_centi": 10000},
    }}
    assert proactive_battery_claim_violates_receipt(claim, receipt)


@pytest.mark.parametrize("claim", [
    "48% battery", "32% humidity", "thirty two percent RH",
    "Battery 48%, humidity 32%", "RH is at thirty-two percent, battery 48%",
    "Humidity is unknown, battery 48%",
    "Battery 48%, humidity 32% RH", "Cell 3.8 V", "Battery 4.8e1%",
    "Cell 3.8 V, 48%", "Battery +48% at +3.8 V", "Battery 4.8e+1% at 38e-1 V",
    "Battery forty-eight percent", "Pet one reports 48%", "Model 1, 48%",
])
def test_correct_typed_claim_still_allowed(claim):
    receipt = {"source": "authenticated_wroom_read_only_aux_status", "data": {
        "fuel_gauge": {"soc_centi": 4800, "cell_mv": 3800}, "sht41": {"rh_centi": 3200},
    }}
    assert not proactive_battery_claim_violates_receipt(claim, receipt)


@pytest.mark.parametrize("claim", [
    "I'm 100% sure that's a mug.",
    "We are 50% done with the checklist.",
    "About 20 percent chance of rain.",
    "Give it 110% effort.",
    "I'm 100% sure the humidity changed.",
    "Model 1, 48%.",
])
def test_benign_non_power_percentages_allowed_without_receipt(claim):
    assert not proactive_battery_claim_violates_receipt(claim, None)


@pytest.mark.parametrize("claim", [
    "Battery 50%.",
    "Charge is at 20 percent.",
    "Only 50% remaining.",
    "10 percent left.",
    "Gauge reads 48%.",
    "Battery 48%, 100% sure!",
    "100.5% humidity.",
    "Humidity is 84%", "Relative humidity is eighty-four percent", "RH = 84%",
    "Humidity is minus 48%", "Humidity is 1,048%",
    "Battery NaN%.",
    "Cell 3.8 V.",
])
def test_power_and_humidity_claims_still_require_matching_receipt(claim):
    assert proactive_battery_claim_violates_receipt(claim, None)


def test_percentage_paired_with_voltage_requires_matching_soc_receipt():
    receipt = {
        "source": "authenticated_wroom_read_only_aux_status",
        "data": {"fuel_gauge": {"soc_centi": 7850, "cell_mv": 3980}},
    }
    assert proactive_battery_claim_violates_receipt(
        "About 60 percent at 3.98 volts.", receipt,
    )
    assert proactive_battery_claim_violates_receipt("60% at 3.98 V.", receipt)
    assert not proactive_battery_claim_violates_receipt(
        "About 78.5 percent at 3.98 volts.", receipt,
    )


@pytest.mark.parametrize("text,blocked", [
    ("Stepping carefully around the desk edge.", True),
    ("I'm moving forward now.", True),
    ("I just picked up the key.", True),
    ("Just rolled back from the ledge.", True),
    ("My navigate job is running, waiting near the desk edge.", False),
    ("I have a navigate job queued.", False),
    ("I am not moving right now.", False),
    ("I won't step near the desk edge.", False),
    ("Motion is paused while checking sensors.", False),
    ("I see a mug on the desk.", False),
])
def test_proactive_unverified_action_claim_guard(text, blocked):
    from desk_robot.personality_policy import proactive_unverified_action_claim

    assert proactive_unverified_action_claim(text) is blocked
    assert not proactive_unverified_action_claim(text, has_verified_motion_receipt=True)
