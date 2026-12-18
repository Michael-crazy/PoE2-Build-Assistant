"""Stage 5: following upstream POBG into the fork (ops/pobg_follow.py), on local repositories."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

import pobg_follow as follow

LOCK = '''version = 1
[[package]]
name = "pobg"
version = "0.18.0"
source = {{ virtual = "." }}
[[package]]
name = "networkx"
version = "{networkx}"
source = {{ registry = "https://pypi.org/simple" }}
[[package]]
name = "typing_extensions"
version = "4.16.0"
source = {{ registry = "https://pypi.org/simple" }}
{extra}'''


def lock(networkx="3.7", extra=""):
    return LOCK.format(networkx=networkx, extra=extra)


def sh(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, text=True, capture_output=True).stdout.strip()


class Pure(unittest.TestCase):
    def test_requirement_changes(self):
        requirements = ["networkx==3.7", "typing-extensions==4.16.0"]
        extra = '[[package]]\nname = "orjson"\nversion = "3.11.0"\nsource = { registry = "https://pypi.org/simple" }\n'
        changed, added, removed = follow.requirement_changes(requirements, lock(), lock("3.8", extra))
        self.assertEqual(changed, {"networkx": ("3.7", "3.8")})
        self.assertEqual(added, ["orjson"])
        self.assertEqual(removed, [])
        self.assertEqual(follow.apply_requirements(requirements, changed), ["networkx==3.8", "typing-extensions==4.16.0"])
        self.assertEqual(follow.requirement_changes(requirements, lock(), lock()), ({}, [], []))

    def test_failures_from_pytest_summary(self):
        out = "....F\nFAILED tests/test_a.py::test_x - AssertionError\nERROR tests/test_b.py - ImportError\n1 failed"
        self.assertEqual(follow.failures(out), ["tests/test_a.py::test_x", "tests/test_b.py"])

    def test_data_is_regenerated_and_committed_when_tables_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            merged = Path(tmp, "pobg")
            (merged / "data/zh_cn/items").mkdir(parents=True)
            (merged / "data/zh_cn/manifest.json").write_text('{"built_at": "1"}', encoding="utf-8")
            (merged / "data/zh_cn/items/uniques.jsonl").write_text('{"a": 1}\n', encoding="utf-8")
            sh(tmp, "init", "-q", str(merged))
            for key, value in (("user.name", "t"), ("user.email", "t@t")):
                sh(merged, "config", key, value)
            sh(merged, "add", "-A")
            sh(merged, "commit", "-q", "-m", "data")
            # The generator stand-in rewrites the manifest's date and, when asked, one table.
            generator = Path(tmp, "gen.py")
            generator.write_text(
                "import sys, pathlib\n"
                "data = pathlib.Path(sys.argv[1], 'data/zh_cn')\n"
                "(data / 'manifest.json').write_text('{\"built_at\": \"2\"}')\n"
                "if sys.argv[2] == 'new':\n"
                "    (data / 'items/uniques.jsonl').write_text('{\"a\": 2}\\n')\n"
                "    (data / 'items/bases.jsonl').write_text('{\"b\": 1}\\n')\n", encoding="utf-8")
            calls = []
            original = follow.DATA_COMMAND, follow.release_check.check
            try:
                follow.DATA_COMMAND = (str(generator), "{pobg}", "{engine}")
                follow.release_check.check = lambda root, pobg, engine, commit: (calls.append(commit) or [], {})
                head = sh(merged, "rev-parse", "HEAD")
                ok, detail, changed = follow.regenerate_data(merged, "same", None, "a" * 40, Path(tmp, "data.log"))
                self.assertEqual((ok, changed), (True, []))
                self.assertEqual(sh(merged, "rev-parse", "HEAD"), head)
                self.assertEqual(sh(merged, "status", "--porcelain"), "")
                ok, detail, changed = follow.regenerate_data(merged, "new", None, "a" * 40, Path(tmp, "data.log"))
                self.assertEqual((ok, changed), (True, ["items/bases.jsonl", "items/uniques.jsonl"]))
                self.assertIn("2 个表变了", detail)
                self.assertNotEqual(sh(merged, "rev-parse", "HEAD"), head)
                self.assertIn("regenerate after merging POBG upstream aaaaaaa", sh(merged, "log", "-1", "--format=%s"))
                self.assertEqual(calls, [head, sh(merged, "rev-parse", "HEAD")])
                follow.release_check.check = lambda root, pobg, engine, commit: (["天赋树不对"], {})
                ok, detail, _ = follow.regenerate_data(merged, "new", None, "a" * 40, Path(tmp, "data.log"))
                self.assertFalse(ok)
                self.assertIn("天赋树不对", detail)
            finally:
                follow.DATA_COMMAND, follow.release_check.check = original

    def test_data_check_needs_a_pob_checkout(self):
        with tempfile.TemporaryDirectory() as tmp:
            results = follow.checks(Path(tmp), Path(tmp), Path(tmp), {"requirements": []}, "python3",
                                    skip={"pytest", "tools", "package", "requirements"})
            self.assertEqual([(r["name"], r["ok"]) for r in results], [("data", False)])
            self.assertIn("--engine", results[0]["detail"])

    def test_status_says_when_upstream_moved(self):
        pin = {"upstream": "u", "upstream_branch": "main", "upstream_base": "a" * 40, "commit": "f" * 40}
        self.assertFalse(follow.status(pin, head="a" * 40)["new"])
        self.assertTrue(follow.status(pin, head="b" * 40)["new"])

    def test_the_repository_pin_names_its_upstream(self):
        pin = follow.load_pin()
        self.assertEqual(pin["upstream"], "https://github.com/GGaryyy/POBG.git")
        self.assertRegex(pin["upstream_base"], r"^[0-9a-f]{40}$")


class Merge(unittest.TestCase):
    """upstream (main) -> fork (poe2-assistant, one commit of its own) -> merge into a work folder."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.upstream, self.fork, self.work = root / "upstream.git", root / "fork.git", root / "work"
        seed = root / "seed"
        sh(root, "init", "-q", "-b", "main", str(seed))
        for key, value in (("user.name", "t"), ("user.email", "t@example.com")):
            sh(seed, "config", key, value)
        (seed / "src").mkdir()
        (seed / "src/tools.py").write_text("one\ntwo\nthree\n", encoding="utf-8")
        (seed / "uv.lock").write_text(lock(), encoding="utf-8")
        sh(seed, "add", "-A")
        sh(seed, "commit", "-q", "-m", "upstream A")
        base = sh(seed, "rev-parse", "HEAD")
        sh(root, "clone", "-q", "--bare", str(seed), str(self.upstream))
        sh(seed, "checkout", "-q", "-b", "poe2-assistant")
        (seed / "src/zh.py").write_text("zh\n", encoding="utf-8")
        sh(seed, "add", "-A")
        sh(seed, "commit", "-q", "-m", "fork F")
        fork_commit = sh(seed, "rev-parse", "HEAD")
        sh(root, "clone", "-q", "--bare", str(seed), str(self.fork))
        self.seed, self.fork_commit = seed, fork_commit
        self.pin_file = root / "pobg.json"
        self.pin_file.write_text(json.dumps({
            "repository": str(self.fork), "branch": "poe2-assistant", "commit": fork_commit,
            "upstream": str(self.upstream), "upstream_branch": "main", "upstream_base": base,
            "requirements": ["networkx==3.7", "typing-extensions==4.16.0"]}), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def upstream_commit(self, path, text, lock_text=None):
        sh(self.seed, "checkout", "-q", "main")
        (self.seed / path).write_text(text, encoding="utf-8")
        if lock_text:
            (self.seed / "uv.lock").write_text(lock_text, encoding="utf-8")
        sh(self.seed, "commit", "-q", "-am", "upstream B")
        sh(self.seed, "push", "-q", str(self.upstream), "main")
        return sh(self.seed, "rev-parse", "HEAD")

    def run_merge(self, *extra):
        return follow.main(["merge", "--pin-file", str(self.pin_file), "--work", str(self.work),
                            "--skip", "pytest", "--skip", "tools", "--skip", "package", "--skip", "data", *extra])

    def report(self):
        return json.loads((self.work / "report.json").read_text(encoding="utf-8"))

    def test_nothing_new(self):
        self.assertEqual(self.run_merge(), 0)
        self.assertIn("没有新提交", self.report()["result"])

    def test_clean_merge_pushes_a_new_branch_and_writes_the_pin(self):
        head = self.upstream_commit("src/tools.py", "one\ntwo\nthree\nfour\n", lock("3.8"))
        self.assertEqual(self.run_merge("--push", "--pin"), 0)
        report = self.report()
        self.assertEqual(report["upstream_head"], head)
        self.assertEqual(report["pushed"], f"claude/pobg-follow-{head[:7]}")
        self.assertEqual(sh(self.fork, "rev-parse", report["pushed"]), report["merge_commit"])
        self.assertEqual(sh(self.fork, "rev-parse", "poe2-assistant"), self.fork_commit)    # not moved
        pin = json.loads(self.pin_file.read_text(encoding="utf-8"))
        self.assertEqual((pin["commit"], pin["upstream_base"]), (report["merge_commit"], head))
        self.assertIn("networkx==3.8", pin["requirements"])
        merged = self.work / "pobg"
        self.assertEqual((merged / "src/zh.py").read_text(encoding="utf-8"), "zh\n")     # the fork's work kept
        self.assertIn("four", (merged / "src/tools.py").read_text(encoding="utf-8"))
        self.assertIn("networkx 3.7→3.8", (self.work / "report.md").read_text(encoding="utf-8"))

    def test_conflict_stops_with_the_files_and_resume_continues(self):
        sh(self.seed, "checkout", "-q", "poe2-assistant")
        (self.seed / "src/tools.py").write_text("one\nTWO (fork)\nthree\n", encoding="utf-8")
        sh(self.seed, "commit", "-q", "-am", "fork edits tools")
        sh(self.seed, "push", "-q", str(self.fork), "poe2-assistant")
        self.upstream_commit("src/tools.py", "one\ntwo (upstream)\nthree\n")
        self.assertEqual(self.run_merge("--push"), 2)
        report = self.report()
        self.assertEqual(report["conflicts"], ["src/tools.py"])
        self.assertNotIn("pushed", report)
        merged = self.work / "pobg"
        (merged / "src/tools.py").write_text("one\ntwo (both)\nthree\n", encoding="utf-8")
        sh(merged, "commit", "-q", "-am", "resolve")
        self.assertEqual(self.run_merge("--resume"), 0)
        self.assertIn("检查都过了", self.report()["result"])

    def test_a_new_dependency_fails_the_requirements_check(self):
        extra = '[[package]]\nname = "orjson"\nversion = "3.11.0"\nsource = { registry = "https://pypi.org/simple" }\n'
        self.upstream_commit("src/tools.py", "one\ntwo\nthree\nfour\n", lock(extra=extra))
        self.assertEqual(self.run_merge("--push"), 1)
        report = self.report()
        self.assertNotIn("pushed", report)
        self.assertEqual(report["checks"][0]["added"], ["orjson"])


if __name__ == "__main__":
    unittest.main()
