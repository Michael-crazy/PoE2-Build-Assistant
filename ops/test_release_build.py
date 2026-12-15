"""R04: the release script reads its pins, fills the release notes and never moves a tag."""
import os
import subprocess
import tempfile
from pathlib import Path
import unittest

import release_build


class ReleaseBuildTests(unittest.TestCase):
    def test_pins_name_github_forks_and_full_commits(self):
        pins = release_build.pins()
        self.assertEqual(set(pins), {"pob", "ee2", "pobg"})
        for repository, commit in pins.values():
            self.assertRegex(repository, r"^https://github\.com/Michael-crazy/[\w.-]+\.git$")
            self.assertRegex(commit, r"^[0-9a-f]{40}$")

    def test_notes_carry_version_changes_checksums_and_no_placeholder(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            (out / "SHA256SUMS.txt").write_text("abc  PoE2-Assistant-v9.9.9.zip\n", encoding="utf-8")
            version, date = release_build.package.release_version()
            text = release_build.notes(out, version, date, reused=True).read_text(encoding="utf-8")
            self.assertIn(f"PoE2-Assistant-v{version}.zip", text)
            self.assertIn("abc  PoE2-Assistant-v9.9.9.zip", text)
            self.assertIn("不需要重新下载助手", text)
            self.assertIn("已保护你的电脑", text)
            self.assertNotRegex(text, r"\{(version|date|changes|checksums|assistant)\}")
            self.assertNotIn("VERSION[", text)
            for word in ("镜像", "国内下载", "网盘"):
                self.assertNotIn(word, text)


class TagTargetTests(unittest.TestCase):
    """--target: the release creates the tag only where none exists, never moves one."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
        self.git = lambda *a: subprocess.run(["git", "-C", str(self.repo), *a], check=True, env=env, text=True,
                                             capture_output=True).stdout.strip()
        self.git("init", "-q")
        self.git("commit", "-q", "--allow-empty", "-m", "one")
        self.first = self.git("rev-parse", "HEAD")
        self.git("commit", "-q", "--allow-empty", "-m", "two")
        self.second = self.git("rev-parse", "HEAD")

    def tearDown(self):
        self.tmp.cleanup()

    def target(self, tag, commit):
        return release_build.tag_target(tag, commit, remote=str(self.repo))

    def test_missing_tag_is_created_at_the_target(self):
        self.assertEqual(self.target("v9.9.9", self.second), ["--target", self.second])

    def test_tag_already_at_the_target_is_used(self):
        self.git("tag", "v9.9.9", self.second)
        self.assertEqual(self.target("v9.9.9", self.second), ["--verify-tag"])
        self.git("tag", "-a", "v9.9.8", "-m", "annotated", self.second)
        self.assertEqual(self.target("v9.9.8", self.second), ["--verify-tag"])

    def test_tag_elsewhere_stops(self):
        self.git("tag", "-a", "v9.9.9", "-m", "annotated", self.first)
        with self.assertRaises(SystemExit):
            self.target("v9.9.9", self.second)

    def test_short_commit_is_refused(self):
        with self.assertRaises(SystemExit):
            self.target("v9.9.9", self.second[:10])


if __name__ == "__main__":
    unittest.main()
