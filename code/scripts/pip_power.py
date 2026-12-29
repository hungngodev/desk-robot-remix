"""First-unit DC demand sensitivity only. See docs/hardware/wiring.md for assumptions."""

import json
import math
import shutil
import subprocess
from dataclasses import dataclass
from itertools import groupby, product

from pip_cart import PLAN

BAT_MAX_A = 4.5  # BQ24075 SLUS810N section 8.3, recommended discharge and OUT
CONVERTER_MIN_V = 2.8  # Pololu S13V30F5, #4082


@dataclass(frozen=True, slots=True)
class Point:
    cell_v: float
    efficiency: float
    path_ohm: float
    hold_a: float  # per servo
    load_a: float  # 5 V
    rail_v: float  # converter input
    pack_a: float


def _logic_load(plan, active):
    audio = plan["audio_output_power_contract"]
    ranges = plan["range_breakout_power_contract"]
    if (audio["amplifier_vdd_v"], audio["speaker_nominal_impedance_ohm"]) != (5, 8):
        raise ValueError("Recalculate for a changed 5 V, 8 ohm audio path")
    if (ranges["modules_per_robot"], ranges["module_vin_v"]) != (8, 3.3):
        raise ValueError("Recalculate for a changed 8-lane 3.3 V range supply")
    # All modules remain powered even while the two muxes are closed.
    sensors = 3.3 * (8 * 0.040 + 0.180) / (0.90 * 5)
    head_audio = 0.347 + 1 / (0.92 * 5) if active else 0.140 + 0.0024
    return head_audio + 0.200 + 0.050 + sensors


def sweep(plan) -> list[Point]:
    """Solve Vrail = Vcell - I*R and input power = output power / efficiency."""
    qty = {p["id"]: p["per_robot"] for p in plan["parts"]}
    links = {p["id"]: p["order_review"] for p in plan["linked_subassemblies"]}
    if (plan["order_review"]["selected_motor_variant"] != "stepper"
            or (qty["stepper"], qty["mg90s"], qty["cliff_obstacle"]) != (2, 2, 8)
            or links["boost_5v_candidate"]["sku"] != "4082"
            or "bq24075_charger_candidate" not in links):
        raise ValueError("Review the motor, sensing, charger and converter model")
    base = _logic_load(plan, True) + qty["stepper"] * 2 * 5 / 50
    points = []
    # Include both the motion floor and the distinct recovery threshold in BatterySafety.h.
    for cell, eff, path, step in product(
        (3.30, 3.35, 3.70, 4.20), (0.85, 0.90), (0.005, 0.055, 0.105), range(6)
    ):
        hold = step / 10
        load = base + qty["mg90s"] * hold
        rail = (cell + math.sqrt(cell**2 - 4 * path * load * 5 / eff)) / 2
        points.append(Point(cell, eff, path, hold, load, rail, load * 5 / eff / rail))
    return points


def dock_headroom(plan, input_limit_a, *, active):
    """Actuators off, 4.7 V at OUT, 90% conversion. Upper bound before other losses."""
    return input_limit_a - 5 * _logic_load(plan, active) / (4.7 * 0.90)


def verify_spice(points: list[Point]) -> int:
    """Compare all roots against an independent constant-power ngspice operating point."""
    checked = 0
    for (cell, eff, path), group in groupby(
        points, key=lambda p: (p.cell_v, p.efficiency, p.path_ohm)
    ):
        expected = list(group)
        netlist = f"""Pip 1S DC demand, Vhold represents amperes per servo
Vbat cell 0 {cell}
Rpath cell rail {path}
Vhold hold 0 0
Breg rail 0 I=5*({expected[0].load_a}+2*V(hold))/({eff}*max(.5,V(rail)))
.options reltol=1e-9 abstol=1e-12
.dc Vhold 0.0 0.5 0.1
.print dc v(rail) i(Vbat)
.end
"""
        result = subprocess.run(
            ["ngspice", "-n", "-b"], input=netlist, text=True, capture_output=True,
            check=True, timeout=10,
        )
        rows = [line.split() for line in result.stdout.splitlines()
                if line.strip() and line.split()[0].isdigit()]
        for row, p in zip(rows, expected, strict=True):
            _, hold, rail, current = map(float, row)
            if not (math.isclose(hold, p.hold_a, abs_tol=1e-6)
                    and math.isclose(rail, p.rail_v, abs_tol=1e-5)
                    and math.isclose(-current, p.pack_a, abs_tol=1e-5)):
                raise ValueError(f"ngspice mismatch for {p}: {row}")
            checked += 1
    return checked


if __name__ == "__main__":
    plan = json.loads(PLAN.read_text())
    points = sweep(plan)
    if shutil.which("ngspice"):
        print(f"ngspice matched {verify_spice(points)} points")
    else:
        print("Analytical results only. ngspice unavailable.")
    print(f"{len(points)} DC cases, "
          f"{sum(p.pack_a > BAT_MAX_A for p in points)} above {BAT_MAX_A} A, "
          f"{sum(p.rail_v < CONVERTER_MIN_V for p in points)} below {CONVERTER_MIN_V} V")
    print("Largest demand", max(points, key=lambda p: p.pack_a))
    for limit, active in product((1.3, 1.5), (True, False)):
        print(f"Dock {limit} A, active={active}, "
              f"headroom {dock_headroom(plan, limit, active=active):+.3f} A")
    print("Demand model only. Portable power and charging remain on HOLD.")
