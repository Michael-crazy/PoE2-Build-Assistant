import json
from datetime import timedelta
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import upstream_watch as uw

BASE = "b" * 40


class TagTests(unittest.TestCase):
    LISTING = "\n".join([
        f"{'1' * 40}\trefs/tags/v2.60.0",          # PoE1 tag in the PoB repo
        f"{'2' * 40}\trefs/tags/v0.23.1",          # older than our base
        f"{'3' * 40}\trefs/tags/v0.24.0",          # annotated: the peeled commit counts
        f"{'4' * 40}\trefs/tags/v0.24.0^{{}}",
        f"{'5' * 40}\trefs/tags/v0.24.1",
        f"{'6' * 40}\trefs/tags/v0.9.9",
        f"{'7' * 40}\trefs/tags/v0.25.0-beta",
        f"{'8' * 40}\trefs/tags/latest",
    ])

    def test_parse_only_v0_tags(self):
        tags = uw.parse_ls_remote(self.LISTING)
        self.assertEqual(set(tags), {"v0.23.1", "v0.24.0", "v0.24.1", "v0.9.9"})
        self.assertEqual(tags["v0.24.0"], "4" * 40)

    def test_select_newest_descendant(self):
        tags = uw.parse_ls_remote(self.LISTING)
        newer = {"4" * 40, "5" * 40, "6" * 40}
        self.assertEqual(uw.select_tag(tags, BASE, newer.__contains__), {"tag": "v0.24.1", "sha": "5" * 40})
        # v0.24.1 not on top of our base (e.g. a hotfix branch): v0.24.0 wins; v0.9.9 < v0.24.0 numerically
        self.assertEqual(uw.select_tag(tags, BASE, {"4" * 40, "6" * 40}.__contains__)["tag"], "v0.24.0")

    def test_base_itself_and_older_tags_are_not_new(self):
        tags = {"v0.23.1": "2" * 40, "v0.23.2": BASE}
        self.assertIsNone(uw.select_tag(tags, BASE, lambda sha: sha != "2" * 40))  # v0.23.1 is an ancestor of base
        self.assertIsNone(uw.select_tag({"v2.61.0": "9" * 40}, BASE, lambda sha: True))

    # Shapes of the real upstream tag lists (2026-12-15): EE2 went v0.16.5 -> v1.0.101 (annotated) and has
    # a few malformed tags; PathOfBuilding-PoE2 also carries PoE1's v1.4.170.x and v2.49.x tags.
    EE2_LISTING = "\n".join([
        f"{'a' * 40}\trefs/tags/v0.16.5",
        f"{'b' * 39}1\trefs/tags/v1.0.101",
        f"{'c' * 40}\trefs/tags/v1.0.101^{{}}",
        f"{'d' * 40}\trefs/tags/0.11.4-testInstallerFix.0",
        f"{'e' * 40}\trefs/tags/v0.9.0-dev",
        f"{'f' * 40}\trefs/tags/test",
    ])
    POB_LISTING = "\n".join([
        f"{'1' * 40}\trefs/tags/v2.49.3",
        f"{'2' * 40}\trefs/tags/v1.4.170.28",
        f"{'3' * 40}\trefs/tags/v0.25.0",
        f"{'4' * 40}\trefs/tags/v0.26.0",
    ])

    def test_ee2_v1_tags_are_followed(self):
        majors = uw.TAG_MAJORS["ee2"]
        tags = uw.parse_ls_remote(self.EE2_LISTING, majors)
        self.assertEqual(tags, {"v0.16.5": "a" * 40, "v1.0.101": "c" * 40})
        self.assertEqual(uw.select_tag(tags, BASE, lambda sha: True, majors), {"tag": "v1.0.101", "sha": "c" * 40})
        # v1.0.101 is the base itself: nothing new
        self.assertIsNone(uw.select_tag({"v1.0.101": BASE}, BASE, lambda sha: True, majors))
        self.assertEqual(uw.version("v1.0.101", None), (1, 0, 101, 0))
        self.assertGreater(uw.version("v1.0.101", None), uw.version("v0.16.5", None))

    def test_pob_poe1_tags_never_win(self):
        majors = uw.TAG_MAJORS["pob"]
        tags = uw.parse_ls_remote(self.POB_LISTING, majors)
        self.assertEqual(set(tags), {"v0.25.0", "v0.26.0"})
        # even if the PoE1 tags were on top of our base, they are not candidates
        everything = dict(uw.parse_ls_remote(self.POB_LISTING, None))
        self.assertEqual(set(everything), {"v2.49.3", "v1.4.170.28", "v0.25.0", "v0.26.0"})
        self.assertEqual(uw.select_tag(everything, BASE, lambda sha: True, majors)["tag"], "v0.26.0")
        self.assertIsNone(uw.version("v2.49.3", majors))


class FindTagTests(unittest.TestCase):
    """find_tag per pin: which tags are listed, fetched and picked."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.w = uw.Watcher({**uw.load_config("/nonexistent.json"), "state": self.tmp.name}, log=lambda m: None)
        self.fetched = []

    def tearDown(self):
        self.tmp.cleanup()

    def fake_git(self, listing):
        def git(repo, *args, log=None, check=True):
            if args[0] == "ls-remote":
                return mock.Mock(returncode=0, stdout=listing)
            if args[0] == "fetch":
                self.fetched += [a.split(":")[0][len("+refs/tags/"):] for a in args if a.startswith("+refs/tags/")]
                return mock.Mock(returncode=0, stdout="")
            if args[0] == "merge-base":  # every listed commit is on top of the base
                return mock.Mock(returncode=0, stdout="")
            raise AssertionError(args)
        return git

    def pin(self, **extra):
        return {"home": self.tmp.name, "upstream": "https://example.invalid/up.git", "base": BASE, **extra}

    def test_ee2_finds_v1(self):
        self.w.git = self.fake_git(TagTests.EE2_LISTING)
        self.assertEqual(self.w.find_tag("ee2", self.pin()), {"tag": "v1.0.101", "sha": "c" * 40})
        self.assertEqual(sorted(self.fetched), ["v0.16.5", "v1.0.101"])

    def test_pob_ignores_poe1_tags(self):
        self.w.git = self.fake_git(TagTests.POB_LISTING)
        self.assertEqual(self.w.find_tag("pob", self.pin()), {"tag": "v0.26.0", "sha": "4" * 40})
        self.assertEqual(sorted(self.fetched), ["v0.25.0", "v0.26.0"])  # PoE1 tags are not even fetched

    def test_pin_field_overrides_majors(self):
        self.w.git = self.fake_git(TagTests.EE2_LISTING)
        self.assertEqual(self.w.find_tag("ee2", self.pin(tag_majors=[0]))["tag"], "v0.16.5")


class NotifyTests(unittest.TestCase):
    def test_dry_run_prints_command_and_sends_nothing(self):
        config = uw.load_config("/nonexistent.json")
        lines = []
        with mock.patch.object(uw.subprocess, "run", side_effect=AssertionError("must not run")):
            result = uw.notify(config, "PoE2 助手：测试。报告：/x/report.md", lines.append)
        self.assertEqual(result["mode"], "dry-run")
        self.assertTrue(result["command"][0].endswith(".npm-global/bin/openclaw"))
        self.assertEqual(result["command"][1:4], ["agent", "--agent", "main"])
        self.assertEqual(result["command"][-1], "--deliver")
        self.assertIn("--message", result["command"])
        self.assertTrue(any("[通知 dry-run]" in line and "--deliver" in line for line in lines))
        self.assertTrue(any("报告：/x/report.md" in line for line in lines))

    def test_send_puts_node_24_first(self):
        config = {**uw.load_config("/nonexistent.json"), "notify": "send"}
        with mock.patch.object(uw.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=0, stdout="ok", stderr="")
            uw.notify(config, "x", lambda m: None)
        env = run.call_args.kwargs["env"]
        self.assertTrue(env["PATH"].startswith(str(Path.home() / ".nvm/versions/node/v24.22.1/bin") + ":"))


class Recorder(uw.Watcher):
    """A watcher whose steps only record their calls; `fail_at` raises in that step."""

    def __init__(self, config, fail_at=None, files=()):
        super().__init__(config, log=lambda m: None)
        self.calls, self.fail_at, self.files = [], fail_at, files
        for name in uw.CHECK_STEPS + uw.PUBLISH_STEPS:
            setattr(self, f"step_{name}", self.recorder(name))

    def recorder(self, name):
        def step(run):
            self.calls.append(name)
            if name == self.fail_at:
                raise uw.StepFailed(f"{name} broke", files=self.files, log="/x/logs/rebase.log")
            return "ok"
        return step


class RunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = {**uw.load_config("/nonexistent.json"), "state": self.tmp.name}

    def tearDown(self):
        self.tmp.cleanup()

    def run_dict(self, steps=()):
        return {"id": "r1", "created": uw.stamp(), "status": "running",
                "targets": {"pob": {"tag": "v0.24.0", "sha": "4" * 40}, "ee2": None},
                "data": {"mode": "index", "reason": "上游新版本", "refresh_before": uw.stamp()},
                "steps": {s: {"done": "t"} for s in steps},
                "old": {"pob": {"base": BASE, "head": "c" * 40}, "ee2": {"base": BASE, "head": "d" * 40}}}

    def test_conflict_stops_before_any_push(self):
        w = Recorder(self.config, fail_at="rebase", files=["src/Modules/Build.lua"])
        state = {"handled": {}, "season": {}, "current": "r1"}
        self.assertEqual(w.execute(self.run_dict(), state), 1)
        self.assertEqual(w.calls, ["prepare", "rebase"])
        self.assertFalse(set(w.calls) & set(uw.PUBLISH_STEPS))
        run = json.loads((Path(self.tmp.name) / "runs/r1/run.json").read_text(encoding="utf-8"))
        self.assertEqual(run["status"], "failed")
        report = (Path(self.tmp.name) / "runs/r1/report.md").read_text(encoding="utf-8")
        self.assertIn("步骤：rebase", report)
        self.assertIn("src/Modules/Build.lua", report)
        self.assertIn("/x/logs/rebase.log", report)
        text = run["notifications"][0]["text"]
        self.assertEqual(run["notifications"][0]["mode"], "dry-run")
        self.assertIn("冲突", text)
        self.assertIn("未推送任何内容", text)
        self.assertIn(str(Path(self.tmp.name) / "runs/r1/report.md"), text)
        self.assertEqual(state["handled"]["pob"]["result"], "failed")
        self.assertIsNone(state["current"])

    def test_every_check_failure_blocks_publishing(self):
        for step in uw.CHECK_STEPS:
            w = Recorder(self.config, fail_at=step)
            w.execute(self.run_dict(), {"handled": {}, "season": {}, "current": "r1"})
            self.assertEqual(w.calls[-1], step)
            self.assertFalse(set(w.calls) & set(uw.PUBLISH_STEPS), step)

    def test_resume_skips_finished_steps(self):
        w = Recorder(self.config)
        state = {"handled": {}, "season": {}, "current": "r1"}
        self.assertEqual(w.execute(self.run_dict(["prepare", "rebase", "engine"]), state), 0)
        self.assertEqual(w.calls, ["data", "commit", "recheck", "export"] + uw.PUBLISH_STEPS)
        self.assertEqual(state["handled"]["pob"]["result"], "published")

    def test_failed_push_resumes_at_that_push(self):
        w = Recorder(self.config, fail_at="push_private")
        state = {"handled": {}, "season": {}, "current": "r1"}
        self.assertEqual(w.execute(self.run_dict(), state), 1)
        run = json.loads((Path(self.tmp.name) / "runs/r1/run.json").read_text(encoding="utf-8"))
        self.assertEqual(run["status"], "publish-failed")
        self.assertEqual(state["current"], "r1")          # kept: the next check continues it
        self.assertIn("下次运行会续推", run["notifications"][0]["text"])
        w2 = Recorder(self.config)
        self.assertEqual(w2.execute(run, state), 0)
        self.assertEqual(w2.calls, ["push_private", "push_public", "push_tag", "release_check"])

    def test_hold_switch_waits_for_release(self):
        config = {**self.config, "hold": True}
        w = Recorder(config)
        state = {"handled": {}, "season": {}, "current": "r1"}
        self.assertEqual(w.execute(self.run_dict(), state), 0)
        self.assertEqual(w.calls, uw.CHECK_STEPS)
        run = json.loads((Path(self.tmp.name) / "runs/r1/run.json").read_text(encoding="utf-8"))
        self.assertEqual(run["status"], "held")
        self.assertIn("等待放行", run["notifications"][0]["text"])
        w.save_state(state)
        w2 = Recorder(config)
        self.assertEqual(w2.release(), 0)
        self.assertEqual(w2.calls, uw.PUBLISH_STEPS)

    def test_failed_tag_not_retried_without_flag(self):
        w = Recorder(self.config)
        w.save_state({"handled": {"pob": {"tag": "v0.24.0", "sha": "4" * 40, "result": "failed"}},
                      "season": {"leagues": ["永久"]}, "current": None})
        w.pins = lambda root=None: {"pob": {"base": BASE, "head": "c" * 40}, "ee2": {"base": BASE, "head": "d" * 40}}
        w.find_tag = lambda key, pin, log=None: {"tag": "v0.24.0", "sha": "4" * 40} if key == "pob" else None
        w.trade_leagues = lambda folder=None: ["永久"]
        self.assertEqual(w.check(), 0)
        self.assertEqual(w.calls, [])
        self.assertEqual(w.check(retry=True), 0)
        self.assertEqual(w.calls[0], "prepare")


class SeasonTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.w = uw.Watcher({**uw.load_config("/nonexistent.json"), "state": self.tmp.name}, log=lambda m: None)

    def tearDown(self):
        self.tmp.cleanup()

    def test_new_league_starts_season_then_weekly_for_two_weeks(self):
        state = {"season": {"leagues": ["永久", "旧赛季"]}}
        self.assertEqual(self.w.season_due(state, ["永久", "旧赛季"])[0], None)
        mode, reason = self.w.season_due(state, ["永久", "新赛季"])
        self.assertEqual(mode, "season")
        self.assertIn("新赛季", reason)
        start = uw.datetime.fromisoformat(state["season"]["started"])
        state["season"]["refreshes"] = [uw.stamp(start)]
        with mock.patch.object(uw, "now", return_value=start + timedelta(days=3)):
            self.assertIsNone(self.w.season_due(state, ["永久", "新赛季"])[0])
        with mock.patch.object(uw, "now", return_value=start + timedelta(days=7, hours=1)):
            self.assertEqual(self.w.season_due(state, ["永久", "新赛季"]), ("season", "赛季更新后每周补跑"))
        state["season"]["refreshes"].append(uw.stamp(start + timedelta(days=7, hours=1)))
        with mock.patch.object(uw, "now", return_value=start + timedelta(days=14, hours=2)):
            self.assertIsNone(self.w.season_due(state, ["永久", "新赛季"])[0])


CHANGELOG_0_1_0 = ("VERSION[0.1.0][2026/11/21]\n\n--- PoE2 助手首个公开版本 ---\n* 简体中文 PoB\n* 游戏内助手\n")
TARGETS = {"pob": {"tag": "v0.24.0", "sha": "4" * 40}, "ee2": {"tag": "v0.16.5", "sha": "5" * 40}}
DATA = {"mode": "index", "reason": "上游新版本"}


def git(*args, cwd=None):
    return uw.subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
                             env={**uw.os.environ, **uw.IDENTITY}).stdout.strip()


class VersionTests(unittest.TestCase):
    def test_bump_patch(self):
        self.assertEqual(uw.bump_patch("0.1.0"), "0.1.1")
        self.assertEqual(uw.bump_patch("0.1.9"), "0.1.10")
        self.assertEqual(uw.bump_patch("1.2.30"), "1.2.31")
        for bad in ("0.1", "v0.1.0", "0.1.0-beta", ""):
            with self.assertRaises(ValueError):
                uw.bump_patch(bad)

    def test_newest_release_and_bad_changelogs(self):
        self.assertEqual(uw.newest_release(CHANGELOG_0_1_0), ("0.1.0", "2026/11/21"))
        for bad in ("VERSION[0.1][2026/11/21]\n", "VERSION[0.1.0]\n", "没有版本\n", ""):
            with self.assertRaises(ValueError, msg=bad):
                uw.newest_release(bad)

    def test_entry_is_read_by_the_release_scripts(self):
        import build_u01_package
        import release_build
        when = uw.datetime(2026, 11, 22, 6, 0, tzinfo=uw.CST)
        text = uw.add_release_entry(CHANGELOG_0_1_0, uw.release_lines(TARGETS, DATA, "0.1.1", when))
        self.assertTrue(text.startswith("VERSION[0.1.1][2026/11/22]\n\n--- 自动更新：跟随上游 ---\n"))
        self.assertIn("* 跟随上游 PoB-PoE2 v0.24.0、EE2 v0.16.5\n", text)
        self.assertIn("* 编年史（PoE2DB）中文数据和市集数据已刷新\n\nVERSION[0.1.0][2026/11/21]\n", text)
        self.assertEqual(uw.newest_release(text), ("0.1.1", "2026/11/22"))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "release").mkdir()
            (root / "release/changelog.txt").write_text(text, encoding="utf-8")
            (root / "release/notes.md").write_text("# {version} {date}\n{changes}\n{checksums}\n{assistant}\n",
                                                   encoding="utf-8")
            self.assertEqual(build_u01_package.release_version(root / "release/changelog.txt"),
                             ("0.1.1", "2026/11/22"))
            (root / "out").mkdir()
            (root / "out/SHA256SUMS.txt").write_text("abc  x.zip\n", encoding="utf-8")
            with mock.patch.object(release_build, "ROOT", root):
                notes = release_build.notes(root / "out", "0.1.1", "2026/11/22", reused=True).read_text(
                    encoding="utf-8")
        self.assertIn("* 跟随上游 PoB-PoE2 v0.24.0、EE2 v0.16.5", notes)
        self.assertNotIn("首个公开版本", notes)  # only the newest entry

    def test_data_only_entry(self):
        lines = uw.release_lines({"pob": None, "ee2": None}, {"reason": "新赛季 S2"}, "0.1.2")
        self.assertIn("--- 自动更新：数据刷新 ---", lines)
        self.assertTrue(any("新赛季 S2" in line for line in lines))

    def test_existing_or_higher_tag_stops(self):
        uw.check_new_tag("v0.1.1", {"v0.1.0": "a" * 40})
        with self.assertRaisesRegex(uw.StepFailed, "已有 tag v0.1.1"):
            uw.check_new_tag("v0.1.1", {"v0.1.0": "a" * 40, "v0.1.1": "b" * 40})
        with self.assertRaisesRegex(uw.StepFailed, "更高的 tag v0.2.0"):
            uw.check_new_tag("v0.1.1", {"v0.1.0": "a" * 40, "v0.2.0": "b" * 40})
        listing = f"{'1' * 40}\trefs/tags/v0.1.0\n{'2' * 40}\trefs/tags/v0.1.1\n{'3' * 40}\trefs/tags/v0.1.1^{{}}\n" \
                  f"{'4' * 40}\trefs/tags/v0.23.1-beta\n"
        self.assertEqual(uw.release_tags(listing), {"v0.1.0": "1" * 40, "v0.1.1": "3" * 40})


class ReleaseGitTests(unittest.TestCase):
    """release_entry and step_push_tag against real local repositories."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.public = root / "public.git"
        git("init", "-q", "--bare", str(self.public))
        self.project = root / "state/runs/r1/project"
        self.project.mkdir(parents=True)
        git("init", "-q", cwd=self.project)
        (self.project / "release").mkdir()
        (self.project / uw.CHANGELOG).write_text(CHANGELOG_0_1_0, encoding="utf-8")
        git("add", "-A", cwd=self.project)
        git("commit", "-q", "-m", "init", cwd=self.project)
        self.old = git("rev-parse", "HEAD", cwd=self.project)
        git("push", "-q", str(self.public), "HEAD:refs/heads/main", "HEAD:refs/tags/v0.1.0", cwd=self.project)
        # the public clone the export step leaves in the run directory
        git("clone", "-q", str(self.public), str(root / "state/runs/r1/public"))
        self.config = {**uw.load_config("/nonexistent.json"), "state": str(root / "state"),
                       "public_remote": str(self.public), "notify": "dry-run"}
        self.w = uw.Watcher(self.config, log=lambda m: None)
        self.run = {"id": "r1", "targets": TARGETS, "data": DATA, "old": {"project": self.old},
                    "new": {"public": self.old}, "steps": {}, "status": "running"}

    def tearDown(self):
        self.tmp.cleanup()

    def remote_tags(self):
        return uw.release_tags(git("ls-remote", "--tags", str(self.public)))

    def test_entry_then_tag(self):
        release = self.w.release_entry(self.run, self.project, None)
        self.assertEqual((release["previous"], release["version"], release["tag"]), ("0.1.0", "0.1.1", "v0.1.1"))
        text = (self.project / uw.CHANGELOG).read_text(encoding="utf-8")
        self.assertEqual(uw.newest_release(text)[0], "0.1.1")
        self.assertEqual(text.count("VERSION[0.1.1]"), 1)
        self.assertTrue(text.endswith(CHANGELOG_0_1_0))
        # a second attempt (resume) rewrites from the old commit: still one new entry
        self.w.release_entry(self.run, self.project, None)
        self.assertEqual((self.project / uw.CHANGELOG).read_text(encoding="utf-8").count("VERSION["), 2)
        self.run["release"] = release
        self.assertIn("v0.1.1 →", self.w.step_push_tag(self.run))
        self.assertEqual(self.remote_tags()["v0.1.1"], self.old)
        self.assertIn("已是目标", self.w.step_push_tag(self.run))  # resumed push: idempotent

    def test_existing_tag_stops_before_anything(self):
        git("push", "-q", str(self.public), "HEAD:refs/tags/v0.1.1", cwd=self.project)
        with self.assertRaisesRegex(uw.StepFailed, "已有 tag v0.1.1"):
            self.w.release_entry(self.run, self.project, None)
        self.assertEqual((self.project / uw.CHANGELOG).read_text(encoding="utf-8"), CHANGELOG_0_1_0)

    def test_tag_elsewhere_is_never_overwritten(self):
        self.run["release"] = self.w.release_entry(self.run, self.project, None)
        (self.project / "x.txt").write_text("x", encoding="utf-8")
        git("add", "-A", cwd=self.project)
        git("commit", "-q", "-m", "other", cwd=self.project)
        other = git("rev-parse", "HEAD", cwd=self.project)
        git("push", "-q", str(self.public), "HEAD:refs/tags/v0.1.1", cwd=self.project)
        with self.assertRaisesRegex(uw.StepFailed, "已有 tag v0.1.1"):
            self.w.step_push_tag(self.run)
        self.assertEqual(self.remote_tags()["v0.1.1"], other)

    def test_bad_changelog_stops(self):
        (self.project / uw.CHANGELOG).write_text("VERSION[0.1][2026/11/21]\n", encoding="utf-8")
        git("commit", "-qam", "bad", cwd=self.project)
        self.run["old"]["project"] = git("rev-parse", "HEAD", cwd=self.project)
        with self.assertRaisesRegex(ValueError, "格式不对"):
            self.w.release_entry(self.run, self.project, None)


class ReleaseFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = {**uw.load_config("/nonexistent.json"), "state": self.tmp.name, "release_check_delay": 0}

    def tearDown(self):
        self.tmp.cleanup()

    def test_hold_keeps_the_tag_until_release(self):
        w = Recorder({**self.config, "hold": True})
        state = {"handled": {}, "season": {}, "current": "r1"}
        w.execute(RunTests.run_dict(self), state)
        self.assertNotIn("push_tag", w.calls)
        w.save_state(state)
        w2 = Recorder({**self.config, "hold": True})
        self.assertEqual(w2.release(), 0)
        self.assertEqual(w2.calls[-2:], ["push_tag", "release_check"])
        self.assertLess(w2.calls.index("push_public"), w2.calls.index("push_tag"))

    def run_with_release(self, w):
        run = {**RunTests.run_dict(self), "new": {"public": "e" * 40},
               "release": {"previous": "0.1.0", "version": "0.1.1", "tag": "v0.1.1", "entry": ["VERSION[0.1.1][x]"],
                           "pushed": uw.stamp(), "commit": "e" * 40,
                           **uw.release_links("Michael-crazy/PoE2-Build-Assistant", "v0.1.1")}}
        w.save_run(run)
        return run

    def test_failed_build_notifies(self):
        w = uw.Watcher(self.config, log=lambda m: None)
        run = self.run_with_release(w)
        found = {"status": "completed", "conclusion": "failure", "url": "https://github.com/x/actions/runs/1"}
        with mock.patch.object(uw, "fetch_release_build", return_value=found) as fetch:
            detail = w.step_release_check(run)
        fetch.assert_called_once_with("https://api.github.com", "Michael-crazy/PoE2-Build-Assistant", "e" * 40)
        self.assertIn("failure", detail)
        self.assertEqual(run["notifications"][0]["mode"], "dry-run")
        self.assertIn("构建失败", run["notifications"][0]["text"])
        self.assertIn("actions/runs/1", run["notifications"][0]["text"])

    def test_unreadable_build_gives_link_and_is_followed_up(self):
        w = uw.Watcher(self.config, log=lambda m: None)
        run = self.run_with_release(w)
        with mock.patch.object(uw, "fetch_release_build", side_effect=OSError("network down")):
            detail = w.step_release_check(run)
        self.assertIn("unknown", detail)
        self.assertIn("actions/workflows/release.yml", detail)
        self.assertNotIn("notifications", run)
        run["steps"] = {s: {"done": "t"} for s in uw.CHECK_STEPS + ["hold"] + uw.PUBLISH_STEPS}
        state = {"handled": {}, "season": {}, "current": "r1"}
        w.execute(run, state)
        self.assertEqual(state["pending_release"]["tag"], "v0.1.1")
        report = (Path(self.tmp.name) / "runs/r1/report.md").read_text(encoding="utf-8")
        self.assertIn("0.1.0 → 0.1.1", report)
        self.assertIn("network down", report)
        # next check: success clears it
        found = {"status": "completed", "conclusion": "success", "url": "https://github.com/x/actions/runs/2"}
        with mock.patch.object(uw, "fetch_release_build", return_value=found):
            w.follow_release(state)
        self.assertNotIn("pending_release", state)
        self.assertNotIn("notifications", uw.read_json(Path(self.tmp.name) / "runs/r1/run.json"))

    def test_release_api_off_reads_nothing(self):
        w = uw.Watcher({**self.config, "release_api": "off"}, log=lambda m: None)
        run = self.run_with_release(w)
        with mock.patch.object(uw, "fetch_release_build", side_effect=AssertionError("must not read")):
            self.assertIn("未查询", w.step_release_check(run))

    def test_fetch_release_build_filters_the_release_workflow(self):
        body = json.dumps({"workflow_runs": [
            {"path": ".github/workflows/ci.yml", "name": "ci", "status": "completed", "conclusion": "success",
             "created_at": "2026-11-22T01:00:00Z", "html_url": "ci"},
            {"path": ".github/workflows/release.yml", "name": "release", "status": "in_progress",
             "conclusion": None, "created_at": "2026-11-22T01:00:01Z", "html_url": "rel"}]}).encode()
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = body
        with mock.patch.object(uw.urllib.request, "urlopen", return_value=response) as urlopen:
            found = uw.fetch_release_build("https://api.github.com", "o/r", "e" * 40)
        self.assertEqual(found, {"status": "in_progress", "conclusion": None, "url": "rel"})
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url,
                         f"https://api.github.com/repos/o/r/actions/runs?event=push&head_sha={'e' * 40}&per_page=20")
        self.assertIsNone(request.get_header("Authorization"))


class PobgNoticeTests(unittest.TestCase):
    """Stage 5: a new upstream POBG commit is notified once (ops/pobg_follow.py merges it by hand)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.logs = []
        self.w = uw.Watcher({**uw.load_config("/nonexistent.json"), "state": self.tmp.name, "notify": "dry-run"},
                            log=self.logs.append)
        self.pin = {"upstream": "https://example.invalid/POBG.git", "upstream_branch": "main", "upstream_base": "a" * 40}
        self.w.home_file = lambda path: json.dumps(self.pin)
        self.head = "a" * 40
        self.w.pobg_status = lambda pin: {"new": self.head != pin["upstream_base"], "upstream_head": self.head,
                                          "upstream_base": pin["upstream_base"]}

    def tearDown(self):
        self.tmp.cleanup()

    def notices(self):
        return [m for m in self.logs if m.startswith("[通知文案]") and "POBG" in m]

    def test_once_per_new_upstream_commit(self):
        state = {}
        self.w.pobg_notice(state)
        self.assertEqual(self.notices(), [])
        self.head = "b" * 40
        self.w.pobg_notice(state)
        self.w.pobg_notice(state)
        self.assertEqual(len(self.notices()), 1)
        self.assertIn("bbbbbbb", self.notices()[0])
        self.assertIn("pobg_follow.py merge", self.notices()[0])
        self.head = "c" * 40
        self.w.pobg_notice(state)
        self.assertEqual(len(self.notices()), 2)

    def test_errors_and_switch_do_not_stop_the_check(self):
        def broken(path):
            raise uw.StepFailed("no home")
        self.w.home_file = broken
        self.w.pobg_notice({})
        self.assertTrue(any("POBG 上游检查失败" in m for m in self.logs))
        self.w.config["pobg_watch"] = False
        self.w.home_file = lambda path: 1 / 0
        self.w.pobg_notice({})


if __name__ == "__main__":
    unittest.main()
