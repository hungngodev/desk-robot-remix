"""Small reviewed adapters for the exact pinned upstream drivers.

Generated copies live in the target build directory. Neither installed packages
nor dependency sources are modified. Fail the build if upstream text drifts.
"""
from pathlib import Path
import hashlib


def replace_once(source: str, old: str, new: str) -> str:
    if source.count(old) != 1:
        raise RuntimeError(f"Pinned driver adapter drift: {old[:100]!r}")
    return source.replace(old, new, 1)


def adapt_wire(source: str) -> str:
    source = replace_once(source, '#include "Wire.h"',
                          '#include "Wire.h"\n#include "room_wire_deadline.h"')
    for signature, error in (
        ("uint8_t TwoWire::requestFrom(uint8_t address, size_t quantity, bool stopBit)", "0"),
        ("uint8_t TwoWire::endTransmission(bool stopBit)", "4"),
    ):
        begin = source.index(signature)
        end = source.index("\nuint8_t TwoWire::", begin + len(signature))
        section = source[begin:end]
        section = replace_once(section, signature + "\n{\n",
            signature + "\n{\n  const desk_robot_room::WireDeadline deadline(micros());\n")
        waits = (
            ["!_p_twim->EVENTS_RXSTARTED && !_p_twim->EVENTS_ERROR",
             "!_p_twim->EVENTS_LASTRX && !_p_twim->EVENTS_ERROR"]
            if error == "0" else
            ["!_p_twim->EVENTS_TXSTARTED && !_p_twim->EVENTS_ERROR",
             "!_p_twim->EVENTS_LASTTX && !_p_twim->EVENTS_ERROR"]
        ) + ["!_p_twim->EVENTS_STOPPED", "!_p_twim->EVENTS_SUSPENDED"]
        for condition in waits:
            section = replace_once(
                section, f"while({condition});",
                "if (!deadline.wait([this]() { return !(" + condition +
                "); }, []() { return micros(); })) {\n"
                "      desk_robot_room::abort_room_wire(*_p_twim);\n"
                "      desk_robot_room::clear_room_wire_pins(_uc_pinSDA, _uc_pinSCL);\n"
                "      rxBuffer.clear();\n      begin();\n      return " + error + ";\n    }",
            )
        if error == "0":
            section = replace_once(
                section,
                "  if (_p_twim->EVENTS_ERROR)\n"
                "  {\n"
                "    _p_twim->EVENTS_ERROR = 0x0UL;\n"
                "  }\n\n"
                "  byteRead = rxBuffer._iHead = _p_twim->RXD.AMOUNT;",
                "  if (_p_twim->EVENTS_ERROR)\n"
                "  {\n"
                "    _p_twim->EVENTS_ERROR = 0x0UL;\n"
                "    const uint32_t error = _p_twim->ERRORSRC;\n"
                "    _p_twim->ERRORSRC = error;\n"
                "    rxBuffer.clear();\n"
                "    return 0;\n"
                "  }\n\n"
                "  byteRead = rxBuffer._iHead = _p_twim->RXD.AMOUNT;",
            )
        source = source[:begin] + section + source[end:]
    return source


def adapt_bme(source: str) -> str:
    source = replace_once(source, "  struct bme68x_data data;\n  uint8_t n_fields;",
                          "  struct bme68x_data data = {};\n  uint8_t n_fields = 0;")
    # Bosch data.status includes NEW_DATA and the gas/heat bits from the
    # *same acquired field*. Numeric plausibility cannot substitute for them.
    source = replace_once(source, "  if (n_fields) {",
                          "  const uint8_t required = BME68X_NEW_DATA_MSK |\n"
                          "      BME68X_GASM_VALID_MSK | BME68X_HEAT_STAB_MSK;\n"
                          "  if (n_fields != 1 || (data.status & required) != required)\n"
                          "    return false;\n\n  if (n_fields) {")
    return replace_once(
        source, "if (data.status & (BME68X_HEAT_STAB_MSK | BME68X_GASM_VALID_MSK))",
        "if ((data.status & required) == required)",
    )


def install(env) -> None:
    project = Path(env.subst("$PROJECT_DIR"))
    generated = Path(env.subst("$BUILD_DIR")) / "room_driver_adapters"
    generated.mkdir(parents=True, exist_ok=True)
    env.Append(CPPPATH=[str(project / "src")])

    def middleware(build_env, node):
        path = Path(node.srcnode().get_abspath())
        adapter = {"Wire_nRF52.cpp": adapt_wire,
                   "Adafruit_BME680.cpp": adapt_bme}.get(path.name)
        if adapter is None:
            return node
        original = path.read_text()
        adapted = adapter(original)
        target = generated / path.name
        if not target.exists() or target.read_text() != adapted:
            target.write_text(adapted)
        (generated / (path.name + ".sha256")).write_text(
            hashlib.sha256(original.encode()).hexdigest() + "\n" +
            hashlib.sha256(adapted.encode()).hexdigest() + "\n")
        # The generated file retains upstream copyright/license headers.
        return build_env.Object(str(target), CPPPATH=build_env.get("CPPPATH", []) + [str(path.parent)])

    env.AddBuildMiddleware(middleware, "*Wire_nRF52.cpp")
    env.AddBuildMiddleware(middleware, "*Adafruit_BME680.cpp")
