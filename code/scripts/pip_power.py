"""First-unit DC demand sensitivity only. See docs/hardware/wiring.md for assumptions."""

import json
import math
import shutil
import subprocess
from dataclasses import dataclass
from itertools import groupby, product

from pip_cart import PLAN

BAT_MAX_A = 4.5  # BQ24075 SLUS810N section 8.3, recommended discharge and OUT
BQ_SC_MIN_V = 0.200  # BAT minus OUT only. SLUS810N sections 8.5 and 9.3.4.2
CONVERTER_MIN_V = 2.8  # Pololu S13V30F5, #4082
LOW_VIN_OUTPUT_A = 1.75  # approximate graph 0J11559 near 2.8 V, not a guaranteed rating


@dataclass(frozen=True, slots=True)
class Point:
    cell_v: float
    efficiency: float
    path_ohm: float
    grip_a: float
    lift_a: float
    load_a: float  # 5 V
    rail_v: float  # converter input
    pack_a: float

    @property
    def outside_bounds(self):
        return self.pack_a > BAT_MAX_A or self.rail_v < CONVERTER_MIN_V

    def hold_limit_a(self, output_cap_a=math.inf):
        """Equal per-servo budget before margin. Negative means even the base fails."""
        current = BAT_MAX_A
        if self.cell_v - current * self.path_ohm < CONVERTER_MIN_V:
            current = (self.cell_v - CONVERTER_MIN_V) / self.path_ohm
        rail = self.cell_v - current * self.path_ohm
        available = min(output_cap_a, self.efficiency * current * rail / 5)
        return (available - (self.load_a - self.grip_a - self.lift_a)) / 2

    def max_path_ohm(self, current_limit_a):
        """Necessary total resistance ceiling for this load on a candidate path."""
        watts = 5 * self.load_a / self.efficiency
        # On the high-voltage root, raising R lowers VIN until a limit is reached.
        min_rail = max(CONVERTER_MIN_V, watts / current_limit_a, self.cell_v / 2)
        if min_rail > self.cell_v:
            return None
        return (self.cell_v - min_rail) * min_rail / watts


def _logic_load(plan, *, capture, speaker_w):
    if not 0 <= speaker_w <= 1:
        raise ValueError("Speaker output must be in the modeled 0–1 W range")
    audio = plan["audio_output_power_contract"]
    ranges = plan["range_breakout_power_contract"]
    if (audio["amplifier_vdd_v"], audio["speaker_nominal_impedance_ohm"]) != (5, 8):
        raise ValueError("Recalculate for a changed 5 V, 8 ohm audio path")
    if (ranges["modules_per_robot"], ranges["module_vin_v"]) != (8, 3.3):
        raise ValueError("Recalculate for a changed 8-lane 3.3 V range supply")
    # All modules remain powered even while the two muxes are closed.
    sensors = 3.3 * (8 * 0.040 + 0.180) / (0.90 * 5)
    head_audio = (0.347 if capture else 0.140) + (speaker_w / (0.92 * 5) if speaker_w else 0.0024)
    return head_audio + 0.200 + 0.050 + sensors


def sweep(
    plan, *, coils=True, speaker_w=1.0, fixed_lift_a=None, cells=(3.30, 3.35, 3.70, 4.20)
) -> list[Point]:
    """Solve Vrail = Vcell - I*R and input power = output power / efficiency."""
    qty = {p["id"]: p["per_robot"] for p in plan["parts"]}
    links = {p["id"]: p["order_review"] for p in plan["linked_subassemblies"]}
    if (plan["order_review"]["selected_motor_variant"] != "stepper"
            or (qty["stepper"], qty["mg90s"], qty["cliff_obstacle"]) != (2, 2, 8)
            or links["boost_5v_candidate"]["sku"] != "4082"
            or "bq24075_charger_candidate" not in links):
        raise ValueError("Review the motor, sensing, charger and converter model")
    if fixed_lift_a is not None and not 0 <= fixed_lift_a <= 0.5:
        raise ValueError("Lift current must be in the modeled 0–0.5 A range")
    base = _logic_load(plan, capture=True, speaker_w=speaker_w)
    if coils:
        base += qty["stepper"] * 2 * 5 / 50
    points = []
    # Include both the motion floor and the distinct recovery threshold in BatterySafety.h.
    if not cells or any(not 3.30 <= v <= 4.20 for v in cells):
        raise ValueError("Cell voltage outside the modeled range")
    for cell, eff, path, step in product(
        cells, (0.85, 0.90), (0.005, 0.055, 0.105), range(6)
    ):
        grip = step / 10
        lift = grip if fixed_lift_a is None else fixed_lift_a
        load = base + grip + lift
        rail = (cell + math.sqrt(cell**2 - 4 * path * load * 5 / eff)) / 2
        points.append(Point(cell, eff, path, grip, lift, load, rail, load * 5 / eff / rail))
    return points


def dock_limits(ohm, tolerance):
    """BQ24075 resistor-programmed ILIM range, SLUS810N §8.5 and Eq. 1."""
    if not 0 <= tolerance < 1 or ohm <= 0:
        raise ValueError("Invalid ILIM resistance or tolerance")
    low = 1500 / (ohm * (1 + tolerance))
    high = 1720 / (ohm * (1 - tolerance))
    if not 0.5 <= low <= high <= 1.5:
        raise ValueError("Outside the modeled 0.5–1.5 A ILIM band")
    return low, high


def dock_headroom(plan, input_limit_a, *, capture, speech, out_v=4.7, efficiency=0.90):
    """Actuators off. Upper bound before other losses, not net battery current."""
    load = _logic_load(plan, capture=capture, speaker_w=float(speech))
    return input_limit_a - 5 * load / (out_v * efficiency)


def _spice_rows(netlist):
    result = subprocess.run(
        ["ngspice", "-n", "-b"], input=netlist, text=True, capture_output=True,
        check=True, timeout=10,
    )
    return [line.split() for line in result.stdout.splitlines()
            if line.strip() and line.split()[0].isdigit()]


def split_rails(plan, *, cell_v=3.30):
    """Sensitivity only. Separate actuator boost after the protected pack and common shunt."""
    if not 3.3 <= cell_v <= 4.2:
        raise ValueError("Cell voltage outside the modeled range")
    logic_a = _logic_load(plan, capture=True, speaker_w=1.0)
    actuator_a = max(point.load_a for point in sweep(plan)) - logic_a
    netlist = f"""Split rails under full load
Vbat cell 0 {cell_v}
Vpath path 0 0
Bcommon cell bus I=(V(cell)-V(bus))/V(path)
Rlogic bus logic 65m
Ract bus act 55m
Bl logic 0 I=5*{logic_a}/(0.85*max(.5,V(logic)))
Ba act 0 I=5*{actuator_a}/(0.85*max(.5,V(act)))
.nodeset v(bus)=3 v(logic)=2.9 v(act)=2.9
.options reltol=1e-9 abstol=1e-12 numdgt=9
.dc Vpath 0.050 0.105 0.005
.print dc v(bus) v(logic) v(act)
.end
"""
    rows = _spice_rows(netlist)
    for expected, row in zip(range(50, 106, 5), rows, strict=True):
        _, path, bus, logic, actuator = map(float, row)
        supply = (cell_v - bus) / path
        branch = (bus - logic) / 0.065 + (bus - actuator) / 0.055
        if (not math.isclose(path * 1000, expected) or min(logic, actuator) <= cell_v / 2
                or not math.isclose(supply, branch, abs_tol=1e-4)):
            raise ValueError(f"Unexpected split-supply operating point: {row}")
        yield expected, bus, logic, actuator, supply


def verify_spice(points: list[Point]) -> int:
    """Compare all roots against an independent constant-power ngspice operating point."""
    checked = 0
    for (cell, eff, path), group in groupby(
        points, key=lambda p: (p.cell_v, p.efficiency, p.path_ohm)
    ):
        expected = list(group)
        slope = 1 if expected[0].lift_a == expected[-1].lift_a else 2
        netlist = f"""Pip 1S DC demand, Vhold represents grip amperes
Vbat cell 0 {cell}
Rpath cell rail {path}
Vhold hold 0 0
.nodeset v(rail)={cell}
Breg rail 0 I=5*({expected[0].load_a}+{slope}*V(hold))/({eff}*max(.5,V(rail)))
.options reltol=1e-9 abstol=1e-12
.dc Vhold 0.0 0.5 0.1
.print dc v(rail) i(Vbat)
.end
"""
        rows = _spice_rows(netlist)
        for row, p in zip(rows, expected, strict=True):
            _, hold, rail, current = map(float, row)
            if not (math.isclose(hold, p.grip_a, abs_tol=1e-6)
                    and math.isclose(rail, p.rail_v, abs_tol=1e-5)
                    and math.isclose(-current, p.pack_a, abs_tol=1e-5)):
                raise ValueError(f"ngspice mismatch for {p}: {row}")
            checked += 1
    return checked


def report_mobile(plan):
    simulate = shutil.which("ngspice")
    checked = 0
    print(f"Capture with both servos held. Extra flat output screen {LOW_VIN_OUTPUT_A} A.")
    for coils, speech in product((True, False), repeat=2):
        points = sweep(plan, coils=coils, speaker_w=float(speech))
        if simulate:
            checked += verify_spice(points)
        worst = max(points, key=lambda p: p.pack_a)
        failures = sum(p.outside_bounds for p in points)
        print(f"Coils={coils}, speech={speech}, {failures}/{len(points)} outside bounds "
              f"({sum(p.pack_a > BAT_MAX_A for p in points)} above {BAT_MAX_A} A, "
              f"{sum(p.rail_v < CONVERTER_MIN_V for p in points)} below {CONVERTER_MIN_V} V)")
        print(f"  Worst at {worst.cell_v:.2f} V, {worst.efficiency:.0%}, "
              f"{worst.path_ohm * 1000:.0f} mΩ, {worst.grip_a:.2f} A/servo. "
              f"Load {worst.load_a:.3f} A, VIN {worst.rail_v:.3f} V, pack {worst.pack_a:.3f} A")
        print(f"  Path loss {worst.pack_a**2 * worst.path_ohm:.2f} W, "
              f"converter loss {worst.rail_v * worst.pack_a - 5 * worst.load_a:.2f} W")
        print(f"  Hold ceiling {worst.hold_limit_a():.3f} A/servo, "
              f"{worst.hold_limit_a(LOW_VIN_OUTPUT_A):.3f} A/servo with output screen. "
              f"200 mV BAT–OUT screen at {1000 * BQ_SC_MIN_V / worst.pack_a:.2f} mΩ")
        if coils and speech:
            for eff in sorted({p.efficiency for p in points}):
                peak = max((p for p in points if p.efficiency == eff), key=lambda p: p.pack_a)
                for rating in (BAT_MAX_A, 5, 6):
                    path = peak.max_path_ohm(rating)
                    bound = "infeasible even at 0 Ω" if path is None else f"≤{path * 1000:.2f} mΩ"
                    print(f"  {eff:.0%}, {rating} A path, total resistance {bound}")
    print("3.50 V, 85%, 105 mΩ, capture and coils on. Separate grip and lift loads.")
    for speaker_w, lift in ((0.25, 0.05), (0.25, 0.4), (0.0, 0.5), (1.0, 0.5)):
        points = sweep(plan, cells=(3.50,), speaker_w=speaker_w, fixed_lift_a=lift)
        if simulate:
            checked += verify_spice(points)
        for p in points:
            if (p.efficiency, p.path_ohm) != (0.85, 0.105):
                continue
            print(f"  {speaker_w:.2f} W, grip {p.grip_a:.2f} A, lift {p.lift_a:.2f} A, "
                  f"load {p.load_a:.3f} A, VIN {p.rail_v:.3f} V, pack {p.pack_a:.5f} A, "
                  f"outside bounds={p.outside_bounds}, "
                  f"above flat screen={p.load_a > LOW_VIN_OUTPUT_A}")
    print(f"ngspice matched {checked} points" if simulate else "Analytical only, no ngspice.")


def report_dock(plan):
    low, high = dock_limits(1180, 0.01)
    print(f"Illustrative dock ILIM for 1.18 kΩ ±1% spans {low:.3f}–{high:.3f} A.")
    for out_v, eff in ((4.7, 0.90), (4.3, 0.85)):
        for capture, speech in ((True, True), (True, False), (False, False)):
            margin = dock_headroom(
                plan, low, capture=capture, speech=speech, out_v=out_v, efficiency=eff
            )
            print(f"  OUT {out_v} V, {eff:.0%}, capture={capture}, speech={speech}, "
                  f"need {low - margin:.3f} A, low-limit headroom {margin:+.3f} A, "
                  f"at 1.3 A {1.3 - low + margin:+.3f} A, at 1.5 A {1.5 - low + margin:+.3f} A")


if __name__ == "__main__":
    plan = json.loads(PLAN.read_text())
    report_mobile(plan)
    report_dock(plan)
    if shutil.which("ngspice"):
        for cell in (3.30, 3.50):
            print(f"Split supply at {cell:.2f} V and 85%: "
                  "common mΩ, bus V, logic V, actuator V, pack A")
            for row in split_rails(plan, cell_v=cell):
                print("%d %.3f %.3f %.3f %.3f" % row)
    print("Demand model only. Portable power and charging remain on HOLD.")
