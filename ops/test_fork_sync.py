"""U04: the scheduled fork sync fast-forwards mirrors and proposes upstream tags by PR, never forces."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import fork_sync

IDENTITY = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
FORK, UPSTREAM = "me/PathOfBuilding-PoE2", "community/PathOfBuilding-PoE2"
PIN = {"name": "poe2-assistant", "repository": f"https://github.com/{FORK}.git",
       "upstream": f"https://github.com/{UPSTREAM}.git"}
SPEC = fork_sync.FORKS["pob"]


class FakeGitHub:
    """Branches per repository in dicts; ancestry from a real local repository (one object store, as a fork
    network shares objects)."""

    def __init__(self, repo):
        self.repo, self.refs, self.pulls, self.writes = repo, {FORK: {}, UPSTREAM: {}}, [], []

    def git(self, *args, check=True):
        return subprocess.run(["git", "-C", str(self.repo), *args], check=check, text=True, capture_output=True)

    def branch_sha(self, repo, branch):
        return self.refs[repo].get(branch)

    def compare(self, repo, base, head):
        if base == head:
            return {"status": "identical", "ahead_by": 0}
        ahead = self.git("merge-base", "--is-ancestor", base, head, check=False).returncode == 0
        behind = self.git("merge-base", "--is-ancestor", head, base, check=False).returncode == 0
        count = int(self.git("rev-list", "--count", f"{base}..{head}").stdout)
        return {"status": "ahead" if ahead else "behind" if behind else "diverged", "ahead_by": count}

    def move_branch(self, repo, branch, sha):
        assert self.compare(repo, self.refs[repo][branch], sha)["status"] == "ahead", "not a fast-forward"
        self.writes.append(("move", branch, sha))
        self.refs[repo][branch] = sha

    def create_branch(self, repo, branch, sha):
        assert branch not in self.refs[repo]
        self.writes.append(("create", branch, sha))
        self.refs[repo][branch] = sha

    def open_pull(self, repo, head, base):
        return next((p for p in self.pulls if p["head"] == head and p["base"] == base), None)

    def create_pull(self, repo, head, base, title, body):
        pull = {"head": head, "base": base, "title": title, "body": body, "html_url": f"pull/{len(self.pulls) + 1}"}
        self.writes.append(("pull", head, base))
        self.pulls.append(pull)
        return pull


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        self.git("init", "-q", "-b", "dev")
        self.v25 = self.commit("upstream v0.25.0")
        self.v26 = self.commit("upstream v0.26.0")
        self.git("checkout", "-q", "-b", "ours")
        self.ours = self.commit("U01: our patch")
        self.git("checkout", "-q", "dev")
        self.dev = self.commit("upstream dev after v0.26.0")
        self.v27 = self.commit("upstream v0.27.0")
        self.gh = FakeGitHub(self.repo)
        self.gh.refs[UPSTREAM] = {"dev": self.v27}
        self.gh.refs[FORK] = {"dev": self.v26, "poe2-assistant": self.ours}
        self.pin = {**PIN, "base": self.v26}
        self.tags = {"v0.25.0": self.v25, "v0.26.0": self.v26, "v0.27.0": self.v27}
        self.said = []

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True, text=True, capture_output=True,
                              env={**os.environ, **IDENTITY}).stdout.strip()

    def commit(self, subject):
        self.git("commit", "-q", "--allow-empty", "-m", subject)
        return self.git("rev-parse", "HEAD")

    def sync(self, dry_run=False):
        return fork_sync.sync(self.gh, "pob", self.pin, SPEC, self.tags, dry_run, self.said.append)

    def test_mirror_fast_forwards_and_new_tag_gets_a_pull_request(self):
        self.assertEqual(self.sync(), [])
        self.assertEqual(self.gh.refs[FORK]["dev"], self.v27)
        self.assertEqual(self.gh.refs[FORK]["sync/upstream-v0.27.0"], self.v27)
        self.assertEqual(self.gh.refs[FORK]["poe2-assistant"], self.ours)  # our branch itself is untouched
        pull = self.gh.pulls[0]
        self.assertEqual((pull["head"], pull["base"]), ("sync/upstream-v0.27.0", "poe2-assistant"))
        self.assertIn("Create a merge commit", pull["body"])
        self.assertIn("2 个新提交", pull["body"])

    def test_second_run_changes_nothing(self):
        self.sync()
        writes = len(self.gh.writes)
        self.assertEqual(self.sync(), [])
        self.assertEqual(len(self.gh.writes), writes)

    def test_dry_run_writes_nothing(self):
        self.assertEqual(self.sync(dry_run=True), [])
        self.assertEqual(self.gh.writes, [])
        self.assertTrue(any("演练" in line for line in self.said))

    def test_merged_tag_means_up_to_date(self):
        self.git("checkout", "-q", "ours")
        self.git("merge", "-q", "--no-ff", "-m", "Merge upstream v0.27.0", self.v27)
        merged = self.git("rev-parse", "HEAD")
        self.gh.refs[FORK]["poe2-assistant"] = merged
        self.gh.refs[FORK]["dev"] = self.v27
        self.assertEqual(self.sync(), [])
        self.assertEqual(self.gh.writes, [])
        self.assertIn("已合并上游最新的发布 tag", self.said[-1])

    def test_diverged_mirror_is_reported_not_forced(self):
        self.git("checkout", "-q", "-b", "forkdev", self.v26)
        self.gh.refs[FORK]["dev"] = self.commit("commit only in the fork's dev")
        problems = self.sync()
        self.assertEqual(len(problems), 1)
        self.assertIn("没有改动", problems[0])
        self.assertNotIn(("move", "dev"), [w[:2] for w in self.gh.writes])
        self.assertEqual(self.gh.pulls[0]["head"], "sync/upstream-v0.27.0")  # the tag PR still comes

    def test_sync_branch_elsewhere_is_left_alone(self):
        self.gh.refs[FORK]["sync/upstream-v0.27.0"] = self.dev
        problems = self.sync()
        self.assertTrue(any("sync/upstream-v0.27.0" in p for p in problems))
        self.assertEqual(self.gh.pulls, [])

    def test_tag_not_on_top_of_base_is_skipped(self):
        self.git("checkout", "-q", "-b", "hotfix", self.v25)
        hotfix = self.commit("v0.27.1 on an old line")
        self.tags["v0.27.1"] = hotfix
        self.sync()
        self.assertEqual(self.gh.pulls[0]["head"], "sync/upstream-v0.27.0")


class TagTests(unittest.TestCase):
    LISTING = "\n".join([
        f"{'1' * 40}\trefs/tags/v2.49.0",
        f"{'2' * 40}\trefs/tags/v0.26.0",
        f"{'3' * 40}\trefs/tags/v0.27.0",
        f"{'4' * 40}\trefs/tags/v0.27.0^{{}}",
        f"{'5' * 40}\trefs/tags/v1.0.101",
        f"{'6' * 40}\trefs/tags/v0.28.0-beta",
    ])

    def test_majors_keep_poe1_tags_out(self):
        self.assertEqual(fork_sync.release_tags(self.LISTING, (0,)), {"v0.26.0": "2" * 40, "v0.27.0": "4" * 40})
        self.assertIn("v1.0.101", fork_sync.release_tags(self.LISTING))

    def test_slug(self):
        self.assertEqual(fork_sync.slug("https://github.com/Michael-crazy/Exiled-Exchange-2.git"),
                         "Michael-crazy/Exiled-Exchange-2")

    def test_pins_name_forks_and_upstreams(self):
        for spec in fork_sync.FORKS.values():
            pin = fork_sync.load_pin(spec["pin"])
            self.assertTrue(fork_sync.slug(pin["repository"]).startswith("Michael-crazy/"))
            fork_sync.slug(pin["upstream"])
            self.assertIn(spec["branch_key"], pin)
            self.assertRegex(pin["base"], r"^[0-9a-f]{40}$")


if __name__ == "__main__":
    unittest.main()
