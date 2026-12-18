"""Stage 5: the release stops when data/pobg/ does not belong to the release's PoB, POBG and assistant data."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import pobg_release_check as gate

POB = "1" * 40
POBG = "2" * 40
COVERAGE = {name: {"expected": 100, "found": 100} for name in gate.REQUIRED_COVERAGE}


def sha1(data):
    return hashlib.sha1(data).hexdigest()


class FakeRepo:
    """sources/, two assistant inputs, two generated files and a manifest that matches them."""

    def __init__(self, root):
        self.root = Path(root)
        (self.root / "sources").mkdir()
        (self.root / "sources/pob-branch.json").write_text(json.dumps({"head": POB}), encoding="utf-8")
        (self.root / "sources/pobg.json").write_text(json.dumps({"commit": POBG}), encoding="utf-8")
        self.write("data/terms/poe2db-1.0/skill_gems.json", b'{"a": 1}\n')
        self.write("sources/pob-gems.json", b'{"b": 2}\n')
        self.write("data/pobg/gems.json", b'{"gems": []}\n')
        self.write("data/pobg/tree/tree_1_0.json", b'{"nodes": {}}\n')
        self.manifest = {
            "schema": 1, "generated_at": "2026-12-18T12:00:00Z", "command": "python3 -B ops/poe2db_update.py --only pobg",
            "pob_commit": POB, "pob_tree_version": "1_0", "pobg_commit": POBG,
            "inputs": {name: sha1((self.root / name).read_bytes())
                       for name in ("data/terms/poe2db-1.0/skill_gems.json", "sources/pob-gems.json")},
            "files": {name: {"sha1": sha1((self.root / "data/pobg" / name).read_bytes()), "bytes": 1}
                      for name in ("gems.json", "tree/tree_1_0.json")},
            "coverage": json.loads(json.dumps(COVERAGE)),
        }
        self.save()

    def write(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def save(self):
        self.write("data/pobg/manifest.json", json.dumps(self.manifest).encode("utf-8"))

    def problems(self):
        return gate.check(self.root)[0]


class ReleaseCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = FakeRepo(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def assertOneProblem(self, *words):
        problems = self.repo.problems()
        self.assertEqual(len(problems), 1, problems)
        for word in words:
            self.assertIn(word, problems[0])

    def test_matching_data_passes(self):
        problems, summary = gate.check(self.repo.root)
        self.assertEqual(problems, [])
        self.assertEqual(summary["coverage"]["gems"], "100/100 (100.0%)")
        self.assertEqual(gate.main(["--root", str(self.repo.root)]), 0)

    def test_missing_manifest_stops(self):
        (self.repo.root / "data/pobg/manifest.json").unlink()
        self.assertOneProblem("没有 data/pobg/manifest.json")
        self.assertEqual(gate.main(["--root", str(self.repo.root)]), 1)
        self.assertEqual(gate.main(["--root", str(self.repo.root), "--report"]), 0)

    def test_unknown_schema_stops(self):
        self.repo.manifest["schema"] = 99
        self.repo.save()
        self.assertOneProblem("schema 99")

    def test_followed_pob_without_regenerating_stops(self):
        (self.repo.root / "sources/pob-branch.json").write_text(json.dumps({"head": "3" * 40}), encoding="utf-8")
        self.assertOneProblem("PoB 1111111111", "3333333333")

    def test_other_pobg_commit_stops(self):
        (self.repo.root / "sources/pobg.json").write_text(json.dumps({"commit": "4" * 40}), encoding="utf-8")
        self.assertOneProblem("POBG", "4444444444")

    def test_changed_assistant_data_stops(self):
        self.repo.write("sources/pob-gems.json", b'{"b": 3}\n')
        self.assertOneProblem("助手数据", "sources/pob-gems.json")

    def test_removed_input_stops(self):
        (self.repo.root / "data/terms/poe2db-1.0/skill_gems.json").unlink()
        self.assertOneProblem("skill_gems.json")

    def test_edited_missing_and_extra_files_stop(self):
        self.repo.write("data/pobg/gems.json", b'{"gems": [1]}\n')
        self.assertOneProblem("内容和清单不符", "gems.json")
        (self.repo.root / "data/pobg/tree/tree_1_0.json").unlink()
        self.repo.write("data/pobg/extra.json", b"{}")
        problems = " ".join(self.repo.problems())
        for word in ("缺少", "tree/tree_1_0.json", "多出", "extra.json"):
            self.assertIn(word, problems)

    def test_crlf_checkout_still_matches(self):
        for name in ("data/pobg/gems.json", "sources/pob-gems.json"):
            path = self.repo.root / name
            path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
        self.assertEqual(self.repo.problems(), [])

    def test_low_coverage_stops(self):
        self.repo.manifest["coverage"]["gems"] = {"expected": 1239, "found": 1200}
        self.repo.save()
        self.assertOneProblem("gems", "1200/1239")
        self.repo.manifest["coverage"]["gems"] = {"expected": 1239, "found": 1227}   # 99.03 %
        self.repo.save()
        self.assertEqual(self.repo.problems(), [])

    def test_every_class_and_ascendancy_is_required(self):
        self.repo.manifest["coverage"]["ascendancies"] = {"expected": 20, "found": 19}
        self.repo.save()
        self.assertOneProblem("ascendancies", "19/20")

    def test_missing_coverage_category_stops(self):
        del self.repo.manifest["coverage"]["currency"]
        self.repo.save()
        self.assertOneProblem("currency")

    def test_if_new_version_only_fails_when_merging_releases(self):
        (self.repo.root / "sources/pobg.json").write_text(json.dumps({"commit": "4" * 40}), encoding="utf-8")
        args = ["--root", str(self.repo.root), "--if-new-version"]
        original = gate.release_pending
        try:
            gate.release_pending = lambda root: False
            self.assertEqual(gate.main(args), 0)
            gate.release_pending = lambda root: True
            self.assertEqual(gate.main(args), 1)
        finally:
            gate.release_pending = original


if __name__ == "__main__":
    unittest.main()
