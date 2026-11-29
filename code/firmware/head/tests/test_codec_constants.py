import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HEAD = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("standard", ["c++11", "c++17"])
def test_reference_codec_configuration_bounds(tmp_path, standard):
    """Compile the real codec constant block without ESP-IDF driver dependencies."""
    compiler = shutil.which("c++")
    assert compiler is not None
    header = (HEAD / "sense/sense_reference_codec.h").read_text()
    constants = header.split("static constexpr uint32_t kRingSize", 1)[1].split(
        "std::atomic<bool> microphone_privacy_muted_", 1
    )[0]
    source = tmp_path / "codec_constants.cc"
    source.write_text(
        '#include <cstdint>\n'
        '#define AUDIO_INPUT_SAMPLE_RATE 16000\n'
        '#define AUDIO_OUTPUT_SAMPLE_RATE 32000\n'
        'constexpr uint32_t kSenseTxScratchSamples = 32000;\n'
        'namespace desk_robot { struct PlaybackReferenceClock {\n'
        'static constexpr uint32_t kReferenceRate = 16000;\n'
        'static constexpr uint32_t kOutputRate = 32000; }; }\n'
        'struct Codec {\nstatic constexpr uint32_t kRingSize' + constants
        + '\n};\nint main() { return Codec::kDelaySamples == EXPECTED ? 0 : 1; }\n'
    )
    for delay, capture, valid in (
        (0, False, True), (90, False, True), (250, False, True),
        (-1, False, False), (251, False, False), (268435456, False, False),
        (0, True, True), (90, True, False), (268435456, True, False),
    ):
        executable = tmp_path / "codec_constants"
        pie_flags = ["-fno-pie", "-no-pie"] if sys.platform.startswith("linux") else []
        command = [
            compiler, f"-std={standard}", "-pedantic-errors", "-Wall", "-Wextra",
            "-Werror", "-Wconversion", "-fsanitize=address,undefined",
            "-fno-sanitize-recover=all", *pie_flags,
            f"-DCONFIG_DESK_ROBOT_AEC_DELAY_MS={delay}",
            f"-DEXPECTED={delay * 16 if valid else 0}U",
        ]
        if capture:
            command.append("-DCONFIG_DESK_ROBOT_AEC_PCM_CAPTURE_ENABLED=1")
        result = subprocess.run(
            [*command, str(source), "-o", str(executable)], capture_output=True, text=True
        )
        if valid:
            assert result.returncode == 0, result.stderr
            subprocess.run([str(executable)], check=True)
        else:
            assert result.returncode != 0
            assert "static assertion failed" in result.stderr, result.stderr
