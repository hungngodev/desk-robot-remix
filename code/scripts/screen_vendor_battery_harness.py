"""Manufacturer sourced 1S candidates versus the robot's whole harness.

This screen separates pack ordering specifications from installed power-path
qualification. It uses the existing power_preflight sizing math and refuses
to infer connector/lead ratings, protection or NTC from a cell rating alone.
Paper eligibility is conditional on the supplied demand and cavity; it does
not establish stock, checkout cost, budget approval or permission to energize.
"""
from __future__ import annotations

import argparse
import json
import re
import runpy
from pathlib import Path

_PACKS = {
    "LP103650": {
        "source": "https://www.lipobattery.us/3-7v-lipo-battery-lp103650-2000mah-7-4wh-with-pcm-and-wires-and-ntc-and-2510-3p/",
        "size_mm": (51.0, 36.0, 10.0),
        "continuous_a": None, "max_discharge_a": 2.0,
        "ntc": "10k", "pcm": True,
        "connector": "2510-3P", "connector_continuous_a": None,
        "lead_continuous_a": None,
    },
    "LPHD7430085": {
        "source": "https://lipo-battery.com/high-rate-discharge-lipo-battery-lphd7430085-5a-3-7v-2000mah-7-4wh/",
        "size_mm": (86.0, 30.0, 7.4),
        "continuous_a": None, "max_discharge_a": 5.0,
        "ntc": "10k", "pcm": True,
        "connector": "Molex 43645-0300", "connector_continuous_a": None,
        "lead_continuous_a": None,
    },
    "PR-CU-R512-22AWG": {
        "source": "https://www.batteryspace.com/custom-polymer-li-ion-battery-3-7v-2000mah-7-4-wh-4a-rate-with-10k-thermistor.aspx",
        "size_mm": (68.0, 50.0, 7.0),
        "continuous_a": None, "max_discharge_a": 4.0,
        "ntc": "10k", "pcm": True,
        "connector": "open ends CU-J484", "connector_continuous_a": None,
        "lead_continuous_a": 4.0,
        "terminal_roles": (("red", "positive"), ("black", "negative_ntc_return"),
                           ("white", "ntc")),
    },
    "PR-CU-R512-JST-SHR": {
        "source": "https://www.batteryspace.com/custom-polymer-li-ion-battery-3-7v-2000mah-7-4-wh-4a-rate-with-10k-thermistor.aspx",
        "size_mm": (68.0, 50.0, 7.0),
        "continuous_a": None, "max_discharge_a": 4.0,
        "ntc": "10k", "pcm": True,
        "connector": "JST SHR-03V-S 30AWG", "connector_continuous_a": 0.86,
        "lead_continuous_a": 0.86,
        "terminal_roles": (("pin_1", "negative"), ("pin_2", "ntc"),
                           ("pin_3", "positive")),
    },
    "NX-MGL00850-1S2P": {
        "source": "https://www.allbatteries.co.uk/li-ion-battery-2x-18650-1s2p-st1-3-6v-6-7ah-22awg-ntc-10k-mgl00850.html",
        "size_mm": (68.9, 37.4, 19.3),
        "continuous_a": 3.4, "max_discharge_a": 3.4,
        "ntc": "10k", "pcm": True,
        "connector": "22AWG 100mm lead; exact terminal and polarity unknown",
        "connector_continuous_a": None, "lead_continuous_a": None,
    },
    "VARTA-VAR56653502013": {
        "source": "https://my.avnet.com/wcm/connect/ccae6ad7-8e6a-4cc7-a362-0c6336823708/AvA-Standard-Batteries-EN-Brochure.pdf",
        "size_mm": (70.0, 38.0, 21.0),
        "continuous_a": 2.5, "max_discharge_a": 2.5,
        "ntc": "10k", "pcm": True,
        "connector": "Molex 5264-0300 with 5263-PBT terminals / 22AWG",
        "connector_continuous_a": None, "lead_continuous_a": None,
    },
    "LITECH-LP1S2P2A2AL005": {
        "source": "https://litechpower.com/product/litech-power-1s2p-3-7v-5-2ah-battery-pack-lp1s2p2a2al005/",
        "size_mm": (66.0, 39.0, 20.0),
        "continuous_a": 2.0, "max_discharge_a": 3.0,
        "ntc": "10k", "pcm": True,
        "connector": "20AWG open ends, terminal not chosen",
        "connector_continuous_a": None, "lead_continuous_a": None,
    },
    "BATTERYSPACE-CU-JAS427": {
        "source": "https://www.batteryspace.com/polymer-li-ion-battery-pack-3-7v-3000mah-11-1wh-5a-rate.aspx",
        "size_mm": (66.5, 37.5, 14.5),  # +1.5mm maker dimensional tolerance
        "continuous_a": None, "max_discharge_a": 5.0,
        "ntc": "10k", "pcm": True,
        "connector": "6in 22AWG open ends, terminal not chosen",
        "connector_continuous_a": None, "lead_continuous_a": None,
    },
    "THOR-18650-1S2P-5200": {
        "source": "https://thorbattery.com/product/thor-18650-1s2p-5200/",
        "size_mm": (65.0, 37.0, 18.4),  # BARE PACK; unfinished PCM adds volume
        # Vendor explicitly limits 10.4 A to the cells; the PCM sets the pack ceiling.
        "continuous_a": None, "max_discharge_a": None,
        "cell_level_max_discharge_a": 10.4,
        "ntc": "optional", "pcm": True,
        "connector": "Default PH2.0; optional NTC and PCM current are unspecified",
        "connector_continuous_a": None, "lead_continuous_a": None,
    },
    "PR-CU-R512-Molex-26AWG": {
        "source": "https://www.batteryspace.com/custom-polymer-li-ion-battery-3-7v-2000mah-7-4-wh-4a-rate-with-10k-thermistor.aspx",
        "size_mm": (68.0, 50.0, 7.0),
        "continuous_a": None, "max_discharge_a": 4.0,
        "ntc": "10k", "pcm": True,
        "connector": "Molex 51021-0300 26AWG", "connector_continuous_a": 2.2,
        "lead_continuous_a": 2.2,
        "terminal_roles": (("pin_1", "positive"), ("pin_2", "ntc"),
                           ("pin_3", "negative_ntc_return")),
    },
}


def catalog() -> dict:
    return {key: dict(value) for key, value in _PACKS.items()}


_TRAY_CAD = Path(__file__).resolve().parents[2] / (
    "docs/cad/remixes/remaining_fit_gauges.scad"
)


def cad_tray_mm(source: Path = _TRAY_CAD) -> tuple[float, float, float]:
    """Read the one current CAD candidate cavity, never a stale CLI default."""
    text = source.read_text(encoding="utf-8")
    sizes = []
    for axis in ("l", "w", "h"):
        matches = re.findall(
            rf"^power_{axis}\s*=\s*([0-9]+(?:\.[0-9]+)?)\s*;",
            text, flags=re.MULTILINE,
        )
        if len(matches) != 1:
            raise ValueError(f"Missing or ambiguous power_{axis} CAD dimension")
        sizes.append(float(matches[0]))
    if not all(0 < dimension < 1000 for dimension in sizes):
        raise ValueError("CAD battery cavity dimensions are invalid")
    return tuple(sizes)


def _selected_connector_match(src, expected_connector, expected_terminal_roles, reasons):
    """Compare exact published identity and pin roles, never certify physical polarity."""
    if expected_connector is None and expected_terminal_roles is None:
        return None
    if (not isinstance(expected_connector, str) or not expected_connector.strip()
            or not isinstance(expected_terminal_roles, dict) or not expected_terminal_roles
            or not all(isinstance(k, str) and k and isinstance(v, str) and v
                       for k, v in expected_terminal_roles.items())):
        raise ValueError("Provide exact selected connector and terminal role mapping together")
    matches = src["connector"] == expected_connector
    if not matches:
        reasons.append("selected_connector_variant_mismatch")
    roles = src.get("terminal_roles")
    if not roles:
        return False if not matches else None
    if dict(roles) != expected_terminal_roles:
        reasons.append("selected_connector_terminal_roles_mismatch")
        return False
    return matches


def evaluate(model: str, demand: dict, *, tray_mm=None,
             wire_relief_mm=8.0, clearance_mm=1.0,
             expected_connector: str | None = None,
             expected_terminal_roles: dict[str, str] | None = None) -> dict:
    if model not in _PACKS:
        raise ValueError("Unknown sourced protected pack model")
    src = _PACKS[model]
    # The existing demand source is the single owner of boost input sizing.
    if not isinstance(demand, dict) or not all(
        isinstance(demand.get(key), (float, int)) and
        not isinstance(demand.get(key), bool) and
        demand[key] > 0 and demand[key] < 100
        for key in ("minimum_rated_cell_and_boost_input_a",
                    "minimum_continuous_cell_input_a")
    ):
        raise ValueError("No valid measured-load power preflight")
    # Both inputs derive from the same peak/continuous 5V load and
    # low-cell boost calculation. A sustained requirement larger than its
    # peak is contradictory, not an alternative battery recommendation.
    if demand["minimum_continuous_cell_input_a"] > demand[
        "minimum_rated_cell_and_boost_input_a"
    ]:
        raise ValueError("Continuous battery demand exceeds peak demand")
    a, b, h = src["size_mm"]
    if tray_mm is None:
        tray_mm = cad_tray_mm()
    lt, wt, ht = tray_mm
    dims = (lt, wt, ht, wire_relief_mm, clearance_mm)
    if not all(type(v) in (int, float) and 0 <= v < 1000 for v in dims):
        raise ValueError("Invalid physical tray or clearance")
    if min(lt, wt, ht) <= 0:
        raise ValueError("Empty battery envelope")
    fit = (h + 2 * clearance_mm <= ht and
           ((a + wire_relief_mm + 2 * clearance_mm <= lt and
             b + 2 * clearance_mm <= wt) or
            (b + wire_relief_mm + 2 * clearance_mm <= lt and
             a + 2 * clearance_mm <= wt)))
    # THOR publishes only bare-pack dimensions. A larger complete pack
    # cannot fit where even the bare envelope fails. Otherwise, the
    # protector, wiring and connector still prevent a positive fit claim.
    bare_only = model == "THOR-18650-1S2P-5200"
    if bare_only:
        bare_fits = (h + 2 * clearance_mm <= ht and
                     ((a + 2 * clearance_mm <= lt and
                       b + 2 * clearance_mm <= wt) or
                      (b + 2 * clearance_mm <= lt and
                       a + 2 * clearance_mm <= wt)))
        fit = None if bare_fits else False
    peak = demand["minimum_rated_cell_and_boost_input_a"]
    cont = demand["minimum_continuous_cell_input_a"]
    # "Maximum discharge current" is not a published continuous rating.
    # All listed manufacturers require a confirmed thermal duty rating for
    # the actual terminal configuration before sustained robot operation.
    pack_max = src["max_discharge_a"]
    cell_ceiling = src.get("cell_level_max_discharge_a")
    if pack_max is not None:
        peak_ok = pack_max >= peak
    else:
        # A cell-level ceiling can rule a pack out, but cannot establish
        # that an unspecified protection circuit supports the required load.
        peak_ok = False if cell_ceiling is not None and cell_ceiling < peak else None
    continuous = src["continuous_a"]
    protected = src.get("pcm") is True
    current_below_budget = peak_ok is False or (continuous is not None and continuous < cont)
    if not protected or current_below_budget:
        pack_ok = False
    elif peak_ok is True and continuous is not None:
        pack_ok = True
    else:
        pack_ok = None
    # A proven cell is still unsafe with a narrower connector/lead assembly.
    conn = src["connector_continuous_a"]
    lead = src["lead_continuous_a"]
    harness_ok = (conn is not None and lead is not None and
                  conn >= peak and lead >= peak)
    reasons = []
    if bare_only:
        reasons.append("full_protected_pack_dimensions_unknown")
    if fit is False:
        reasons.append("protected_pack_does_not_fit_existing_cavity")
    if pack_max is None:
        reasons.append("manufacturer_assembled_pack_peak_discharge_rating_missing")
        if peak_ok is False:
            reasons.append("cell_level_discharge_below_peak_budget")
    elif peak_ok is False:
        reasons.append("pack_max_discharge_below_peak_budget")
    if continuous is None:
        reasons.append("manufacturer_continuous_discharge_rating_missing")
    if not protected:
        reasons.append("pack_protection_missing_or_unconfirmed")
    if current_below_budget:
        reasons.append("pack_current_rating_below_load_budget")
    if conn is None or lead is None:
        reasons.append("exact_connector_or_lead_ampacity_missing")
    if any(rating is not None and rating < peak for rating in (conn, lead)):
        reasons.append("exact_connector_or_lead_ampacity_insufficient")
    # These are published assignments, not continuity or polarity measurements.
    terminal_roles = src.get("terminal_roles")
    if not terminal_roles:
        reasons.append("manufacturer_terminal_pinout_missing")
    connector_match = _selected_connector_match(
        src, expected_connector, expected_terminal_roles, reasons,
    )
    ntc = src.get("ntc")
    if ntc != "10k":
        reasons.append("pack_ntc_10k_not_fitted_in_exact_variant")
    ntc_curve = src.get("ntc_curve")
    has_ntc_curve = isinstance(ntc_curve, dict) and (
        type(ntc_curve.get("r25_ohm")) in (int, float)
        and ntc_curve.get("r25_ohm") == 10000
        and type(ntc_curve.get("b25_85_k")) in (int, float)
        and 3000 <= ntc_curve.get("b25_85_k") <= 4500
        and type(ntc_curve.get("tolerance_pct")) in (int, float)
        and 0 < ntc_curve.get("tolerance_pct") <= 5
        and isinstance(ntc_curve.get("part_id"), str)
        and bool(ntc_curve.get("part_id").strip())
    )
    if ntc == "10k" and not has_ntc_curve:
        reasons.append("pack_ntc_curve_or_tolerance_unknown")
    if model == "THOR-18650-1S2P-5200":
        reasons.append("bare_cell_envelope_not_complete_protected_pack")
        reasons.append("pcm_current_limit_and_connector_configuration_unselected")
    purchase_blockers = list(reasons)
    if not all(type(value) in (int, float) and 0 < value < 1000
               for value in src["size_mm"]):
        purchase_blockers.append("published_pack_dimensions_missing_or_invalid")
    if connector_match is None:
        purchase_blockers.append("selected_harness_not_specified_or_pinout_unconfirmed")
    roles = dict(terminal_roles) if terminal_roles else {}
    if (len(roles) != 3 or set(roles.values()) not in (
            {"positive", "negative", "ntc"},
            {"positive", "negative_ntc_return", "ntc"})):
        purchase_blockers.append("manufacturer_terminal_pinout_incomplete")
    # Published current ratings must be actual numbers, not bools/coercions.
    if not all(type(rating) in (int, float) and 0 < rating < 100
               for rating in (pack_max, continuous, conn, lead)):
        purchase_blockers.append("published_current_ratings_missing_or_invalid")
    physical_blockers = ["physical_harness_wiring_not_verified",
                         "physical_pack_protection_not_verified",
                         "physical_pack_ntc_not_verified",
                         "fuel_gauge_not_qualified",
                         "charger_ntc_circuit_not_qualified",
                         "physical_power_and_fit_trials_not_executed"]
    reasons += physical_blockers
    return {
        "model": model, "vendor_source": src["source"],
        "protected": protected, "ntc": ntc,
        "connector_variant": src["connector"],
        "published_terminal_roles": dict(terminal_roles) if terminal_roles else None,
        "connector_matches_selected_harness_on_paper": connector_match,
        "physical_harness_wiring_verified": False,
        "assembled_pack_mm": None if bare_only else src["size_mm"],
        "bare_pack_mm": src["size_mm"] if bare_only else None,
        "cell_level_max_discharge_a": cell_ceiling,
        "pack_fits_current_tray_on_paper": fit,
        "pack_peak_within_published_max_on_paper": peak_ok,
        "pack_current_enough_on_paper": pack_ok,
        "harness_ampacity_enough_on_paper": harness_ok,
        "pack_purchase_eligible_from_published_specs": (
            not purchase_blockers and fit is True and pack_ok is True
            and harness_ok and connector_match is True
        ),
        "pack_purchase_spec_blockers": purchase_blockers,
        "purchase_scope": "pack_and_selected_harness_only_not_complete_power_path",
        "power_demand_independently_verified": False,
        "checkout_and_budget_approved": False,
        "physical_pack_and_power_path_qualified": False,
        "physical_qualification_blockers": physical_blockers,
        # Legacy whole-system field is not the pack ordering decision.
        "complete_power_path_safe_to_buy": False,
        "blocking_reasons": reasons,
    }


def main():
    def parse_terminal_roles(raw: str) -> dict[str, str]:
        def role_object(pairs: list[tuple[str, object]]) -> dict[str, str]:
            roles: dict[str, str] = {}
            for pin, role in pairs:
                if pin in roles:
                    raise argparse.ArgumentTypeError("terminal roles contain a repeated field")
                if not pin.strip() or not isinstance(role, str) or not role.strip():
                    raise argparse.ArgumentTypeError("terminal roles require nonblank strings")
                roles[pin] = role
            return roles

        try:
            roles = json.loads(raw, object_pairs_hook=role_object)
        except json.JSONDecodeError as exc:
            raise argparse.ArgumentTypeError("expected valid JSON for terminal roles") from exc
        if not isinstance(roles, dict) or not roles:
            raise argparse.ArgumentTypeError("terminal roles must be a nonempty JSON object")
        return roles

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--peak-5v-a", required=True, type=float)
    parser.add_argument("--continuous-5v-a", required=True, type=float)
    parser.add_argument("--tray-length-mm", type=float)
    parser.add_argument("--tray-width-mm", type=float)
    parser.add_argument("--tray-height-mm", type=float)
    parser.add_argument("--expected-connector")
    parser.add_argument("--expected-terminal-roles", type=parse_terminal_roles)
    args = parser.parse_args()
    connector = args.expected_connector
    roles = args.expected_terminal_roles
    if (connector is None) != (roles is None) or (connector is not None and not connector.strip()):
        parser.error(
            "provide a nonblank --expected-connector and --expected-terminal-roles together"
        )
    sizing = runpy.run_path(
        str(Path(__file__).with_name("power_preflight.py")))
    demand = sizing["size_5v_supply"](
        args.peak_5v_a, args.continuous_5v_a)
    cad = cad_tray_mm()
    tray = tuple(
        override if override is not None else baseline
        for override, baseline in zip(
            (args.tray_length_mm, args.tray_width_mm, args.tray_height_mm),
            cad, strict=True,
        )
    )
    print(json.dumps({
        "load_source": "hypothetical until operator measured",
        "sizing": demand,
        "candidates": [evaluate(
            name, demand, tray_mm=tray,
            expected_connector=connector, expected_terminal_roles=roles,
        ) for name in _PACKS],
    }, indent=2))


if __name__ == "__main__":
    main()
