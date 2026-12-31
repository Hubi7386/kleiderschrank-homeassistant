"""The reader of the basket, without the hardware: its C++ runs here on made-up answers of the module."""

import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import REPOSITORY

COMPONENT = REPOSITORY / "esphome" / "components" / "korbleser"


def test_reader_and_basket(tmp_path: Path) -> None:
    compiler = shutil.which("g++") or shutil.which("clang++")
    if compiler is None:
        pytest.skip("no C++ compiler")
    program = tmp_path / "test"
    subprocess.run(
        [
            compiler,
            *("-std=c++20", "-O1", "-Wall", "-Wextra", "-Werror"),
            *("-fsanitize=address,undefined", "-fno-sanitize-recover=all"),
            f"-I{COMPONENT}",
            str(REPOSITORY / "tests" / "firmware" / "test_korbleser.cpp"),
            *("-o", str(program)),
        ],
        check=True,
        timeout=300,
    )
    result = subprocess.run([program], capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr
