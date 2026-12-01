"""Exercise the real modular pin validator with minimal ESP-IDF type stubs."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HEAD = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("standard", ["c++11", "c++17"])
def test_modular_pin_bounds(tmp_path: Path, standard: str) -> None:
    compiler = shutil.which("c++")
    assert compiler is not None, "A native C++ compiler is required"
    driver = tmp_path / "driver"
    driver.mkdir()
    (tmp_path / "sdkconfig.h").write_text(
        "#define CONFIG_SCCB_HARDWARE_I2C_PORT0 1\n"
        "#define CONFIG_SCCB_HARDWARE_I2C_DRIVER_NEW 1\n"
    )
    pins = ", ".join(f"GPIO_NUM_{i} = {i}" for i in range(49))
    (driver / "gpio.h").write_text(f"enum gpio_num_t {{ GPIO_NUM_NC = -1, {pins} }};\n")
    (driver / "i2c_types.h").write_text("enum i2c_port_t { I2C_NUM_0, I2C_NUM_1 };\n")
    source = tmp_path / "pin_bounds.cc"
    source.write_text(r'''
#include "config.h"
#include <cassert>
#include <limits>
using namespace desk_robot_modular_config;
constexpr int good[] = {1, 2};
constexpr int duplicate[] = {1, 1};
constexpr int reserved[] = {1, 19};
static_assert(valid_pins(good, 2), "valid pins");
static_assert(!valid_pins(good, 3), "oversized count");
static_assert(!valid_pins(duplicate, 2), "duplicate pin");
static_assert(!valid_pins(reserved, 2), "reserved pin");
static_assert(!unique_before(good, 3, 3), "oversized prefix");
int main(int argc, char**) {
    const int one[] = {2};
    const std::size_t too_many = static_cast<std::size_t>(argc) + 1;
    const auto maximum = std::numeric_limits<std::size_t>::max();
    assert(valid_pins(one, 0));
    assert(valid_pins(one, 1));
    assert(!valid_pins(one, too_many));
    assert(!valid_pins(one, maximum));
    assert(!unique_before(one, 3, too_many));
    assert(!unique_before(one, 3, maximum));
    assert(unique_before(one, 3, 1));
    assert(!unique_before(one, 2, 1));
    assert(!valid_pin(-1));
    assert(!valid_pin(std::numeric_limits<int>::min()));
    assert(!valid_pin(std::numeric_limits<int>::max()));
}
''')
    binary = tmp_path / "pin_bounds"
    flags = [
        "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
        "-fno-omit-frame-pointer",
    ]
    if sys.platform.startswith("linux"):
        flags += ["-no-pie"]
    subprocess.run(
        [compiler, f"-std={standard}", "-Wall", "-Wextra", "-Wconversion", "-Werror",
         *flags, "-I", str(tmp_path), "-I", str(HEAD / "modular"), str(source),
         "-o", str(binary)],
        check=True, timeout=60,
    )
    subprocess.run([str(binary)], check=True, timeout=30)
