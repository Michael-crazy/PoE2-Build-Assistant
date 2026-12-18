"""The package's MCP server end to end: pobg/run_pobg.py as the package lays it out, started over stdio
by ops/pobg_smoke.py. Needs a clean POBG checkout at sources/pobg.json's commit in POBG_HOME and a Python
with POBG's dependencies in POBG_PYTHON (default: this one); skipped without them (CI's mcp job sets both)."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ops"))
import build_u01_package as package  # noqa: E402
import pobg_smoke  # noqa: E402

PIN = json.loads((ROOT / "sources/pobg.json").read_text(encoding="utf-8"))
HOME = os.environ.get("POBG_HOME")
PYTHON = os.environ.get("POBG_PYTHON", sys.executable)


def has_mcp(python):
    return subprocess.run([python, "-c", "import mcp"], capture_output=True).returncode == 0


def mini_package(root, checkout):
    """PoB/ with what the MCP server reads: pobg/ (no lib, the test's Python has the dependencies),
    backend/scripts, backend/data/terms and 版本.json, laid out as build() lays them out."""
    pob = root / "PoB"
    (pob / "backend/scripts").mkdir(parents=True)
    for name in package.backend_scripts():
        shutil.copy2(ROOT / "scripts" / name, pob / "backend/scripts" / name)
    terms = pob / "backend/data/terms"
    shutil.copytree(ROOT / "data/terms/poe2db-1.0", terms / "poe2db-1.0", ignore=shutil.ignore_patterns("pages"))
    (terms / "pob-localization").mkdir(parents=True)
    shutil.copy2(ROOT / "data/terms/pob-localization/passives.json", terms / "pob-localization/passives.json")
    (pob / "版本.json").write_text(json.dumps({"version": "9.9.9", "pobg_commit": PIN["commit"]}), encoding="utf-8")
    lib = root / "lib"
    lib.mkdir()
    package.install_pobg(pob, Path(checkout), lib, PIN["commit"])
    return pob


@unittest.skipUnless(HOME and Path(HOME, "src/tools/mcp_server.py").is_file() and has_mcp(PYTHON),
                     "needs POBG_HOME (POBG checkout) and a Python with its dependencies")
class PackagedServer(unittest.TestCase):
    def test_smoke(self):
        with tempfile.TemporaryDirectory() as tmp:
            pob = mini_package(Path(tmp), HOME)
            env = {k: v for k, v in os.environ.items() if not k.startswith(("POBG_", "POE2_ASSISTANT_"))}
            result = pobg_smoke.check(pob, PYTHON, env=env)
        self.assertEqual(result["problems"], [], json.dumps(result, ensure_ascii=False, indent=1))
        self.assertIn('"9.9.9"', result["calls"]["version"])
        self.assertIn("pob_current_build", result["tools"])   # the launcher points the engine tools at the package


if __name__ == "__main__":
    unittest.main()
