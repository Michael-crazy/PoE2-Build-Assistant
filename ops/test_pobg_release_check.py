"""Stage 5: the release stops when the POBG fork's data/zh_cn/ does not belong to the release's PoB and terms."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

import pobg_release_check as gate

POB = "1" * 40
TABLES = {"passive_tree/nodes.jsonl": 3, "items/uniques.jsonl": 2, "currency/currency.jsonl": 1,
          "skill_gems/gems.jsonl": 2}


def game_versions(*versions):
    """src/GameVersions.lua as PoB writes it, with these tree versions."""
    rows = "".join(f'\t["{v}"] = {{\n\t\tdisplay = "{v}",\n\t\tnum = {float(v.replace("_", "."))},\n\t}},\n'
                   for v in versions)
    return ("treeVersionList = { " + ", ".join(f'"{v}"' for v in versions) + " }\n"
            "latestTreeVersion = treeVersionList[#treeVersionList]\n"
            "defaultTreeVersion = treeVersionList[1]\n"
            "treeVersions = {\n" + rows + "}\n")


def git(*args, cwd):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout.strip()


class FakeRepos:
    """An assistant tree (sources/, terms) and a POBG git checkout whose data/zh_cn matches them."""

    def __init__(self, root):
        self.root = Path(root) / "assistant"
        self.pobg = Path(root) / "pobg"
        self.write(self.root, "sources/pob-branch.json", json.dumps({"head": POB}))
        self.write(self.root, "data/terms/pob-localization/passives.json",
                   json.dumps({"terms_version": "poe2db-1.0", "pob_tree_version": "1_0", "nodes": {}}))
        for name, count in TABLES.items():
            self.write(self.pobg, f"data/zh_cn/{name}", "".join(json.dumps({"i": i}) + "\n" for i in range(count)))
        self.manifest = {
            "format": 1, "built_at": "2026-12-18T12:00:00Z", "generator": "ops/pobg_data.py",
            "pob_commit": POB, "tree_version": "1_0", "terms_version": "poe2db-1.0", "pob_tree_version": "1_0",
            "sets": list(gate.REQUIRED_SETS), "counts": dict(TABLES),
        }
        self.save()
        self.engine = Path(root) / "pob"
        self.write(self.engine, "src/GameVersions.lua", game_versions("0_1", "0_4", "1_0"))

    @staticmethod
    def write(base, name, text):
        path = base / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))

    def save(self):
        self.write(self.pobg, "data/zh_cn/manifest.json", json.dumps(self.manifest))
        self.commit()

    def commit(self):
        if not (self.pobg / ".git").exists():
            git("init", "-q", cwd=self.pobg)
        git("add", "-A", cwd=self.pobg)
        git("commit", "-q", "--allow-empty", "-m", "data", cwd=self.pobg)
        self.pin(git("rev-parse", "HEAD", cwd=self.pobg))

    def pin(self, commit):
        self.write(self.root, "sources/pobg.json",
                   json.dumps({"repository": str(self.pobg), "commit": commit}))

    def problems(self, engine=None):
        return gate.check(self.root, self.pobg, engine)[0]


class ReleaseCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repos = FakeRepos(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def assertOneProblem(self, *words, engine=None):
        problems = self.repos.problems(engine)
        self.assertEqual(len(problems), 1, problems)
        for word in words:
            self.assertIn(word, problems[0])

    def test_matching_data_passes(self):
        problems, summary = gate.check(self.repos.root, self.repos.pobg, self.repos.engine)
        self.assertEqual(problems, [])
        self.assertEqual((summary["tables"], summary["records"], summary["latest_tree"]), (4, 8, "1_0"))
        self.assertEqual(gate.main(["--root", str(self.repos.root), "--pobg", str(self.repos.pobg)]), 0)

    def test_without_a_checkout_the_pin_is_cloned(self):
        self.assertEqual(gate.run(self.repos.root, None, None)[0], [])
        self.repos.pin("5" * 40)
        self.assertIn("取不到 POBG", gate.run(self.repos.root, None, None)[0][0])

    def test_checkout_not_at_the_pin_stops(self):
        self.repos.pin("4" * 40)
        self.assertOneProblem("4444444444")

    def test_missing_manifest_stops(self):
        (self.repos.pobg / "data/zh_cn/manifest.json").unlink()
        self.repos.commit()
        self.assertOneProblem("没有 data/zh_cn/manifest.json")
        args = ["--root", str(self.repos.root), "--pobg", str(self.repos.pobg)]
        self.assertEqual(gate.main(args), 1)
        self.assertEqual(gate.main(args + ["--report"]), 0)

    def test_unknown_format_stops(self):
        self.repos.manifest["format"] = 99
        self.repos.save()
        self.assertOneProblem("format 99")

    def test_followed_pob_without_regenerating_stops(self):
        self.repos.write(self.repos.root, "sources/pob-branch.json", json.dumps({"head": "3" * 40}))
        self.assertOneProblem("PoB 1111111111", "3333333333")

    def test_old_gem_index_stops(self):
        root, pobg = self.repos.root, self.repos.pobg
        (root / "sources/pob-gems.json").write_text(json.dumps({"source": {"commit": "b" * 40}}), encoding="utf-8")
        self.assertOneProblem("宝石索引")
        (pobg / "data/pob").mkdir(parents=True)
        (pobg / "data/pob/gems.json").write_text(json.dumps({"pob": {"commit": "b" * 40}}), encoding="utf-8")
        self.assertEqual(self.repos.problems(), [])

    def test_other_terms_stop(self):
        self.repos.manifest["terms_version"] = "poe2db-0.5"
        self.repos.save()
        self.assertOneProblem("terms_version", "poe2db-0.5", "poe2db-1.0")

    def test_old_tree_stops(self):
        self.repos.manifest["tree_version"] = "0_4"
        self.repos.save()
        self.assertOneProblem("0_4", "1_0")

    def test_tree_behind_pob_stops(self):
        self.repos.write(self.repos.engine, "src/GameVersions.lua", game_versions("0_1", "0_4", "1_0", "1_1"))
        self.assertEqual(self.repos.problems(), [])
        self.assertOneProblem("PoB 最新天赋树是 1_1", engine=self.repos.engine)

    def test_missing_set_stops(self):
        self.repos.manifest["sets"].remove("kg")
        self.repos.save()
        self.assertOneProblem("sets", "kg")

    def test_tables_must_match_counts(self):
        self.repos.write(self.repos.pobg, "data/zh_cn/items/uniques.jsonl", '{"i": 0}\n')
        self.repos.commit()
        self.assertOneProblem("记录数和清单不符", "items/uniques.jsonl", "清单 2，实际 1")
        (self.repos.pobg / "data/zh_cn/currency/currency.jsonl").unlink()
        self.repos.write(self.repos.pobg, "data/zh_cn/old.jsonl", "{}\n")
        self.repos.commit()
        problems = " ".join(self.repos.problems())
        for word in ("缺少", "currency/currency.jsonl", "多出", "old.jsonl"):
            self.assertIn(word, problems)

    def test_empty_table_stops(self):
        self.repos.write(self.repos.pobg, "data/zh_cn/items/uniques.jsonl", "\n")
        self.repos.manifest["counts"]["items/uniques.jsonl"] = 0
        self.repos.save()
        self.assertOneProblem("是空的", "items/uniques.jsonl")

    def test_crlf_checkout_counts_the_same(self):
        path = self.repos.pobg / "data/zh_cn/passive_tree/nodes.jsonl"
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
        self.assertEqual(self.repos.problems(), [])

    def test_if_new_version_only_fails_when_merging_releases(self):
        self.repos.pin("4" * 40)
        args = ["--root", str(self.repos.root), "--pobg", str(self.repos.pobg), "--if-new-version"]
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
