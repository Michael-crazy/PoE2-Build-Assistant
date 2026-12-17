"""U04: following upstream by merging keeps our history (a fast-forward of the published branch)."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import pob_branch
import rebase_check


class MergeModeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = Path(self.tmp.name)
        self.repo = self.work / "repo"
        self.git("init", "-q", "-b", "upstream", str(self.repo), cwd=self.work)
        self.write("up.txt", "1\n")
        self.commit("upstream 1")
        self.old = self.rev("HEAD")
        self.git("checkout", "-q", "-b", "ours")
        for n in range(pob_branch.MIGRATED + 2):  # migrate commits (U01 last of them) + two later ones
            subject = "U01: hook" if n == pob_branch.MIGRATED - 1 else f"P0{n}: patch {n}"
            self.write(f"ours{n}.txt", f"{n}\n")
            self.commit(subject)
        self.ours = self.rev("HEAD")
        self.git("checkout", "-q", "upstream")
        self.write("up.txt", "2\n")
        self.commit("upstream 2")
        self.new = self.rev("HEAD")

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args, cwd=None):
        env = {**os.environ, **rebase_check.IDENTITY}
        return subprocess.run(["git", *args], cwd=cwd or self.repo, env=env, check=True, text=True,
                              capture_output=True).stdout.strip()

    def write(self, name, text):
        (self.repo / name).write_text(text, encoding="utf-8")

    def commit(self, subject):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", subject)

    def rev(self, ref):
        return self.git("rev-parse", ref)

    def test_merge_is_a_fast_forward_of_our_branch(self):
        report = rebase_check.merge(self.repo, self.old, self.new, self.ours)
        self.assertEqual(report["conflicts"], [])
        self.assertEqual((report["upstream_commits"], report["mode"]), (1, "merge"))
        head = report["head"]
        self.assertEqual(self.git("rev-list", "--parents", "-1", head).split()[1:], [self.ours, self.new])
        self.git("merge-base", "--is-ancestor", self.ours, head)  # raises when not a fast-forward
        self.assertEqual(self.git("show", f"{head}:up.txt"), "2")

    def test_already_merged_upstream_changes_nothing(self):
        first = rebase_check.merge(self.repo, self.old, self.new, self.ours)["head"]
        again = rebase_check.merge(self.repo, self.new, self.new, first)
        self.assertEqual((again["head"], again["upstream_commits"]), (first, 0))

    def test_conflict_is_reported_and_aborted(self):
        self.git("checkout", "-q", "ours")
        self.write("up.txt", "ours\n")
        self.commit("P09: touch upstream file")
        ours = self.rev("HEAD")
        report = rebase_check.merge(self.repo, self.old, self.new, ours)
        self.assertIsNone(report["head"])
        self.assertEqual(report["conflicts"][0]["files"], ["up.txt"])
        self.assertEqual(self.git("status", "--porcelain", "--untracked-files=no"), "")

    def test_replay_commit_is_the_migrate_commits_on_the_new_upstream(self):
        head = rebase_check.merge(self.repo, self.old, self.new, self.ours)["head"]
        self.git("checkout", "-q", head)
        self.git("update-ref", "refs/heads/upstream-onto", self.new)
        first = rebase_check.our_first_commits(self.repo, pob_branch.MIGRATED)
        self.assertEqual(self.git("log", "-1", "--format=%s", first[-1]), "U01: hook")
        migrated = rebase_check.migrated_on_onto(self.repo, self.work, "merge")
        self.assertEqual(self.git("rev-list", "--count", f"{self.new}..{migrated}"), str(pob_branch.MIGRATED))
        self.assertEqual(self.git("show", f"{migrated}:up.txt"), "2")
        names = self.git("ls-tree", "--name-only", migrated).split()
        self.assertIn(f"ours{pob_branch.MIGRATED - 1}.txt", names)
        self.assertNotIn(f"ours{pob_branch.MIGRATED}.txt", names)
        self.assertEqual(self.rev("HEAD"), head)  # the checked tree is untouched
        self.assertFalse((self.work / "replay-worktree").exists())


if __name__ == "__main__":
    unittest.main()
