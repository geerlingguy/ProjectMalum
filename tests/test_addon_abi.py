# SPDX-License-Identifier: MIT
"""core/kext/addon_slot.h has every member where the add-ons expect it."""
from __future__ import annotations

import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CC = shutil.which("clang") or shutil.which("gcc")


class AddonAbi(unittest.TestCase):
    @unittest.skipUnless(CC, "no host C compiler")
    def test_offsets(self) -> None:
        for language in (("-xc", "-std=c11"), ("-xc++", "-std=c++20")):
            with self.subTest(language):
                subprocess.run([CC, *language, "-Wall", "-Wextra", "-Werror", "-fsyntax-only", f"-I{ROOT / 'core/kext'}",
                                ROOT / "tests/drivers/addon_abi_driver.c"], check=True)


if __name__ == "__main__":
    unittest.main()
