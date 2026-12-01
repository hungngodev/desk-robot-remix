"""Exercise the real Sense pin validator with minimal ESP-IDF header stand-ins."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("standard", ["c++11", "c++17"])
def test_sense_pin_validation_bounds(tmp_path, standard):
    compiler = shutil.which("c++")
    assert compiler is not None, "A native C++ compiler is required"
    driver = tmp_path / "driver"
    driver.mkdir()
    pins = ["GPIO_NUM_NC = -1", *(f"GPIO_NUM_{i} = {i}" for i in range(49))]
    (driver / "gpio.h").write_text("enum gpio_num_t {" + ",".join(pins) + "};\n")
    (driver / "i2c_types.h").write_text("enum { I2C_NUM_0, I2C_NUM_1 };\n")
    (tmp_path / "sdkconfig.h").write_text(
        "#define CONFIG_SCCB_HARDWARE_I2C_PORT0 1\n"
        "#define CONFIG_SCCB_HARDWARE_I2C_DRIVER_NEW 1\n"
    )
    source = tmp_path / "pin_test.cc"
    source.write_text(r'''
#include "config.h"
#include <cassert>
#include <limits>
using namespace desk_robot_sense_config;
constexpr int good[] = {0, 1, 48};
constexpr int duplicate[] = {0, 1, 0};
constexpr int reserved[] = {0, 19};
static_assert(valid_pins(good, 3), "valid pins");
static_assert(!valid_pins(duplicate, 3), "duplicate pins");
static_assert(!valid_pins(reserved, 2), "reserved pin");
static_assert(valid_pins(good, 0), "empty prefix");
int main() {
    volatile std::size_t beyond = 4;
    const int one[] = {5};
    assert(!valid_pins(good, beyond));
    assert(!unique_before(good, 7, beyond));
    assert(!valid_pins(one, std::numeric_limits<std::size_t>::max()));
    assert(!unique_before(one, 7, std::numeric_limits<std::size_t>::max()));
    assert(valid_pins(one, 1));
    assert(unique_before(one, 7, 1));
    assert(!unique_before(one, 5, 1));
    assert(unique_before(one, 5, 0));
    assert(!valid_pin(std::numeric_limits<int>::min()));
    assert(!valid_pin(std::numeric_limits<int>::max()));
}
''')
    executable = tmp_path / "pin_test"
    flags = ["-fsanitize=address,undefined", "-fno-sanitize-recover=all",
             "-fno-omit-frame-pointer"]
    if sys.platform.startswith("linux"):
        flags.append("-no-pie")
    sense = Path(__file__).resolve().parents[1] / "sense"
    subprocess.run(
        [compiler, f"-std={standard}", "-Wall", "-Wextra", "-Wconversion", "-Werror",
         *flags, "-I", str(tmp_path), "-I", str(sense), str(source), "-o", str(executable)],
        check=True, timeout=60,
    )
    subprocess.run([str(executable)], check=True, timeout=10)
