"""Owned station hardware must never be mistaken for five extra robot MCUs."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _record(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def test_owned_feather_allocated_once_to_required_shared_station():
    inventory = _record("docs/hardware/fleet-inventory.json")
    plan = _record("docs/hardware/full-feature-plan.json")
    controller = next(
        row for row in inventory["components"]
        if row["component"] == "Adafruit Feather nRF52840"
    )
    station = next(
        row for row in plan["room_pod"]["modules"]
        if row["id"] == "room_controller"
    )
    assert plan["target_robots"] == 5
    # 2026-12-04 stock audit: Feather is not owned (0) and replaced by Seeed XIAO nRF52840.
    assert controller["owned_count"] == station["reported_owned_total"] == 0
    assert controller["needed_per_robot"] == 0
    assert controller["needed_for_shared_station"] == 0
    assert controller["needed_for_five"] == 0
    assert station["quantity_per_room"] == 1  # ONE station for five pets
    assert "XIAO nRF52840" in station["name"]
    assert "uninspected" in controller["usage"]
    assert "read-only USB room station" in controller["usage"]

    profiles = (
        ROOT / "code/firmware/room_station/platformio.ini"
    ).read_text(encoding="utf-8")
    assert "board = adafruit_feather_nrf52840" in profiles
    assert "default_envs = xiao_nrf52840_room_bench" in profiles
    assert "[env:feather_nrf52840_room_full]" in profiles
    assert "[env:xiao_nrf52840_room_bench]" in profiles
    assert "[env:xiao_nrf52840_room_full]" in profiles
    # A selected firmware target is not an inspected PCB or power qualification.
    assert station["location"].endswith("not yet an approved controller")


def test_berryimu_spare_does_not_replace_selected_mpu6050():
    inventory = _record("docs/hardware/fleet-inventory.json")
    plan = _record("docs/hardware/full-feature-plan.json")
    parts = {p["id"]: p for p in plan["parts"]}
    assert parts["imu"]["per_robot"] == 1
    assert "MPU6050" in parts["imu"]["name"]
    assert "BerryIMU" not in parts["imu"]["name"]
    owned = {p["component"]: p for p in inventory["components"]}
    berry = next(p for name, p in owned.items() if name.startswith("OzzMaker BerryIMU"))
    assert berry["needed_per_robot"] == berry["needed_for_five"] == 0
    assert "additional_units_unconfirmed_if_only_one" not in berry
    assert berry["functionality_tested"] is False
    mpu = next(p for name, p in owned.items() if name.startswith("MPU6050 six-axis"))
    assert mpu["needed_per_robot"] == 1
    assert mpu["needed_for_five"] == plan["target_robots"] == 5
    assert mpu["functionality_tested"] is False
    fallback = owned["LSM6DS3TR-C six-axis IMU breakout"]
    assert fallback["needed_per_robot"] == fallback["needed_for_five"] == 0
    assert "selected MPU6050 is proven unsuitable" in fallback["note"]
    assert "MPU6050 remains the selected first-unit IMU" in inventory["note"]
    assert "BerryIMU replaces new IMU procurement" not in inventory["note"]
    parts_doc = (ROOT / "docs/hardware/parts.md").read_text(encoding="utf-8")
    assert "| MPU6050 motion board | 1 / 5 |" in parts_doc
    assert "| BerryIMU motion board | 0 required |" in parts_doc
    assert "BerryIMU remains a photographed spare" in parts_doc


def test_station_and_imu_supersessions_retained_in_decision_log():
    decisions = (ROOT / "docs/decision-log.md").read_text(encoding="utf-8")
    assert "Feather/USB-C breakout/continuous servo are spares" in decisions
    assert "**2026-11-23 owned station allocation supersession:**" in decisions
    assert "ONE shared read-only room" in decisions
    assert "reported_owned_total=1" in decisions
    assert "feather_nrf52840_room_bench" in decisions
    assert "not an authorized" in decisions
    assert "BerryIMU remains" in decisions


def test_parts_table_allocates_feather_to_one_station_without_spare_confusion():
    parts = (ROOT / "docs/hardware/parts.md").read_text(encoding="utf-8")
    assert "| Adafruit Feather nRF52840 | One reported owned |" in parts
    assert "ONE shared read-only room station serving five pets" in parts
    assert "physical assembly remain unqualified" in parts
    assert "Adafruit USB-C breakout #4090 and DFRobot SER0043 continuous servo" in parts
    assert "Adafruit Feather nRF52840, Adafruit USB-C breakout" not in parts


def test_historical_builder_table_uses_current_eight_ranges_and_two_muxes():
    import re

    plan = _record("docs/hardware/full-feature-plan.json")
    roles = {part["id"]: part for part in plan["parts"]}
    assert roles["cliff_obstacle"]["per_robot"] == 8
    assert roles["i2c_mux"]["per_robot"] == 2
    parts = (ROOT / "docs/hardware/parts.md").read_text(encoding="utf-8")
    missing_core = parts.split("## Missing for one complete core", 1)[1].split(
        "\n## ", 1
    )[0]
    rows = [row for row in missing_core.splitlines() if row.startswith("| ")]
    range_rows = [
        row for row in rows if "VL53L0X" in row and re.search(r"\bcarriers?\b", row)
    ]
    assert len(range_rows) == 3
    quantities = []
    for row in range_rows:
        quantity = re.fullmatch(r"(\d+) / (\d+)", row.split("|")[2].strip())
        assert quantity is not None, row
        quantities.append(tuple(map(int, quantity.groups())))
    assert sorted(quantities) == [(1, 5), (3, 15), (4, 20)]
    assert any("0x70 lanes 5–7" in row and "3 / 15" in row for row in range_rows)
    mux_rows = [row for row in rows if "TCA9548A mux" in row]
    assert len(mux_rows) == 1
    assert "| 2 / 10 |" in mux_rows[0]
    assert "0x71 accessory mux" in mux_rows[0]
    assert "eight matching carriers in all" in parts
    assert "fallback only if the selected MPU6050 is proven unsuitable" in parts


def test_xiao_station_ownership_and_build_order_contracts():
    """#897 & #1009: XIAO ownership pointer and preinstall->compile->verify->upload sequence."""
    wiring = (ROOT / "docs/hardware/full-feature-wiring-and-shopping.md").read_text(
        encoding="utf-8"
    )
    assert "reported-owned Feather" not in wiring
    assert "reported owned Feather" not in wiring
    assert "code/firmware/room_station/README.md" in wiring
    ini = (ROOT / "code/firmware/room_station/platformio.ini").read_text(encoding="utf-8")
    assert "REUSE the user's reported owned Feather" not in ini
    readme = (ROOT / "code/firmware/room_station/README.md").read_text(encoding="utf-8")
    selected = readme.split("## Selected XIAO build and test sequence", 1)[1].split(
        "### Legacy Feather analog reference", 1,
    )[0]
    for env in ("xiao_nrf52840_room_bench", "xiao_nrf52840_room_full"):
        pre = selected.index(f"--environment {env} --install-transitives")
        comp = selected.index(f"pio run -d code/firmware/room_station -e {env}")
        ver = selected.index(f"--environment {env} --verify-adapted-drivers")
        up = selected.index(f"pio run -d code/firmware/room_station -e {env} -t upload")
        assert pre < comp < ver < up
