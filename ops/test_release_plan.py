"""R04: which events publish a release, and with which tag."""
import unittest

import build_u01_package
import release_plan

SHA = "a" * 40
OTHER = "b" * 40


def decide(event, ref, tags=None, releases=(), publish_input=False, version="0.1.11"):
    return release_plan.decide(event, ref, SHA, version, tags or {}, lambda tag: tag in releases,
                               publish_input=publish_input)


class DecideTests(unittest.TestCase):
    def test_new_changelog_version_on_main_creates_the_tag_at_the_pushed_commit(self):
        plan = decide("push", "refs/heads/main", tags={"v0.1.10": OTHER})
        self.assertEqual((plan["tag"], plan["publish"], plan["target"]), ("v0.1.11", True, SHA))

    def test_main_push_without_a_new_version_publishes_nothing(self):
        for commit in (SHA, OTHER):
            plan = decide("push", "refs/heads/main", tags={"v0.1.11": commit})
            self.assertFalse(plan["publish"])
            self.assertEqual(plan["target"], "")

    def test_main_push_skips_when_the_release_exists(self):
        self.assertFalse(decide("push", "refs/heads/main", releases={"v0.1.11"})["publish"])

    def test_pushed_tag_still_publishes_without_creating_a_tag(self):
        plan = decide("push", "refs/tags/v0.1.11", tags={"v0.1.11": SHA})
        self.assertEqual((plan["tag"], plan["publish"], plan["target"]), ("v0.1.11", True, ""))

    def test_pushed_tag_skips_when_the_release_exists(self):
        self.assertFalse(decide("push", "refs/tags/v0.1.11", releases={"v0.1.11"})["publish"])

    def test_manual_run_builds_only_unless_publish_is_asked(self):
        plan = decide("workflow_dispatch", "refs/heads/claude/x")
        self.assertEqual((plan["publish"], plan["target"]), (False, ""))
        plan = decide("workflow_dispatch", "refs/heads/main", publish_input=True)
        self.assertEqual((plan["publish"], plan["target"]), (True, SHA))

    def test_manual_publish_only_from_main(self):
        with self.assertRaises(SystemExit):
            decide("workflow_dispatch", "refs/heads/claude/x", publish_input=True)

    def test_changelog_version_matches_the_package_version(self):
        self.assertEqual(release_plan.changelog_version(), build_u01_package.release_version()[0])


if __name__ == "__main__":
    unittest.main()
