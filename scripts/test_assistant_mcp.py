"""The assistant's MCP server (assistant_mcp.py): its tables and helpers, and, with POBG at hand, the
server it builds. The server checks run in a subprocess with POBG_PYTHON (default: this Python) and
POBG_HOME (a POBG checkout); without them they are skipped (CI's mcp job sets both)."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import assistant_mcp as am  # noqa: E402

HOME = os.environ.get("POBG_HOME")
PYTHON = os.environ.get("POBG_PYTHON", sys.executable)


class CleanLines(unittest.TestCase):
    def test_strips_the_id_tail_poe2db_glues_on(self):
        self.assertEqual(am.clean_zh_line("+5 任意属性base strength 5 base dexterity 5 base intelligence 5"),
                         "+5 任意属性")
        self.assertEqual(am.clean_zh_line("+8 力量 base strength 8"), "+8 力量")

    def test_keeps_lines_without_one(self):
        for line in ("+5 任意属性", "攻击速度加快 8%", "+10 最大生命", "技能伤害提高 10% (DoT)"):
            self.assertEqual(am.clean_zh_line(line), line)

    def test_drops_bare_ids(self):
        self.assertIsNone(am.clean_zh_line("base strength 5"))
        self.assertIsNone(am.clean_zh_line("local_display_nearby_enemies"))
        self.assertIsNone(am.clean_zh_line(None))


class Names(unittest.TestCase):
    names = am.Names()

    def test_1_0_classes_and_ascendancies(self):
        self.assertEqual(self.names.english_class("决斗者"), "Duelist")
        self.assertEqual(self.names.english_class("暗影"), "Shadow")
        self.assertEqual(self.names.english_class("女巫"), "Witch")
        self.assertEqual(self.names.english_class("深渊巫妖"), "Abyssal Lich")
        self.assertEqual(self.names.english_class("abyssal lich"), "Abyssal Lich")
        self.assertTrue(self.names.is_base_class("Duelist"))
        self.assertFalse(self.names.is_base_class("Abyssal Lich"))
        self.assertEqual(self.names.class_zh("Abyssal Lich"), "深渊巫妖")

    def test_nicknames_and_unknowns(self):
        self.assertEqual(self.names.english_class("武僧"), "Monk")
        self.assertEqual(self.names.english_class("女术士"), "Sorceress")
        self.assertIsNone(self.names.english_class("乱写"))

    def test_gems_both_ways(self):
        self.assertEqual(self.names.gems_en.get("火球"), "Fireball")
        self.assertEqual(self.names.gems_zh.get("Fireball"), "火球")


class Versions(unittest.TestCase):
    def test_repository(self):
        out = am.assistant_version(Path("/nonexistent"), HERE.parent)
        top = next(line for line in (HERE.parent / "release/changelog.txt").read_text(encoding="utf-8").splitlines()
                   if line.startswith("VERSION["))
        self.assertIn(out["assistant"]["version"], top)
        self.assertFalse(out["packaged"])
        pin = json.loads((HERE.parent / "sources/pob-branch.json").read_text(encoding="utf-8"))
        self.assertEqual(out["assistant"]["pob_commit"], pin["head"])

    def test_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "版本.json").write_text(json.dumps({"version": "1.2.3", "date": "2027/01/01",
                                                          "pobg_commit": "abc", "zip": "x"}), encoding="utf-8")
            out = am.assistant_version(Path(tmp), Path(tmp, "backend"))
        self.assertTrue(out["packaged"])
        self.assertEqual(out["assistant"]["version"], "1.2.3")
        self.assertNotIn("zip", out["assistant"])

    def test_data(self):
        status = {"catalog": {"pob2_tree_version": "1_0", "path": "/secret"},
                  "datasets": [{"name": "gems", "records": 9, "newest_fetched_at": "2027-01-01", "path": "/x"}]}
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "manifest.json").write_text(json.dumps({"generated": "2027-01-02", "files": [1]}), encoding="utf-8")
            out = am.data_version(status, tmp)
        self.assertEqual(out, {"manifest": {"generated": "2027-01-02"}, "tree_version": "1_0",
                               "datasets": [{"name": "gems", "records": 9, "newest_fetched_at": "2027-01-01"}]})

    def test_tables(self):
        self.assertFalse(set(am.TOOLS) & set(am.REMOVED_TOOLS))
        self.assertIn("version", am.TOOLS)
        self.assertEqual(am.SERVER_NAME, "pobg")


# Run inside the subprocess: build the server and print what the checks below read.
PROBE = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
import assistant_mcp as am
server = am.build_server()
from src.tools import mcp_server as m
low = server._lowlevel_server
tools = server._tool_manager.list_tools()
out = {"name": low.name, "tools": sorted(t.name for t in tools),
       "prompts": sorted(p.name for p in server._prompt_manager.list_prompts()),
       "texts": [low.instructions or "", m.build_workflow()] + [t.description or "" for t in tools]}
bt = m.build_tools()
def attempt(fn, *a, **k):
    try:
        return {"ok": fn(*a, **k)}
    except Exception as exc:
        return {"error": str(exc)}
out["path"] = {name: attempt(bt.path_to, name, ["反斥"]) for name in ("女巫", "决斗者", "暗影", "武僧", "乱写")}
out["path_lich"] = attempt(bt.path_to, "女巫", ["反斥"], ascendancy="深渊巫妖")
out["verify"] = attempt(bt.verify_build, passives=["女巫", "深渊巫妖", "反斥"])
out["builds_class"] = attempt(bt.reference_builds, class_name="女巫", limit=3)
top = next((row for row in out["builds_class"]["ok"]["common"]["main_skills"] if row.get("name_zh_cn")), {})
out["top_skill"] = top
out["builds_skill"] = attempt(bt.reference_builds, main_skill=top.get("name_zh_cn") or "火球", limit=3)
lines = []
for node in m.service().passives.values():
    lines += node.get("stats_zh_tw") or []
lines += [row.get("text_zh_tw") for row in m.service().stat_rows if row.get("text_zh_tw")]
out["passive_lines"] = lines
import asyncio
called = asyncio.run(server.call_tool("version", {}))
out["version"] = {"ok": json.loads("".join(getattr(part, "text", "") for part in called.content))}
print(json.dumps(out, ensure_ascii=False, default=str))
"""


def _has_pobg():
    if not (HOME and Path(HOME, "src/tools/mcp_server.py").is_file()):
        return False
    return subprocess.run([PYTHON, "-c", "import mcp"], capture_output=True).returncode == 0


@unittest.skipUnless(_has_pobg(), "needs POBG_HOME (POBG checkout) and a Python with its dependencies")
class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        env = dict(os.environ, POBG_HOME=HOME, POE2_ASSISTANT_BACKEND=str(HERE),
                   POE2_ASSISTANT_ENGINE=str(HERE.parent / "nonexistent-engine"))
        done = subprocess.run([PYTHON, "-c", PROBE, str(HERE)], capture_output=True, text=True,
                              encoding="utf-8", env=env, timeout=900)
        if done.returncode:
            raise AssertionError(done.stderr[-3000:])
        cls.out = json.loads(done.stdout.strip().splitlines()[-1])

    def test_tool_snapshot(self):
        tools = self.out["tools"]
        new = sorted(set(tools) - set(am.TOOLS))
        self.assertFalse(new, f"POBG has new tools {new}: add each to assistant_mcp.TOOLS (hosted) or "
                              "REMOVED_TOOLS (left out), after checking what it does")
        self.assertEqual(tools, sorted(am.TOOLS))
        self.assertEqual(self.out["prompts"], sorted(am.PROMPTS))
        self.assertEqual(self.out["name"], am.SERVER_NAME)

    def test_no_word_of_removed_tools(self):
        for text in self.out["texts"]:
            for name in [*am.REMOVED_TOOLS, "pob_update", "install_desktop"]:
                self.assertNotIn(name, text)

    def test_class_names(self):
        path = self.out["path"]
        self.assertEqual(path["女巫"]["ok"]["class"], "Witch")
        self.assertEqual(path["武僧"]["ok"]["class"], "Monk")
        for name in ("决斗者", "暗影"):   # routed once the 1.0 tree is in the data, explained in Chinese until then
            if "error" in path[name]:
                self.assertIn(name, path[name]["error"])
                self.assertNotRegex(path[name]["error"], "[A-Za-z]{4,} (?:is|has|not)")
        self.assertIn("不认识", path["乱写"]["error"])
        lich = self.out["path_lich"]
        if "error" in lich:
            self.assertIn("深渊巫妖", lich["error"])
        else:
            self.assertEqual(lich["ok"]["ascendancy"], "Abyssal Lich")

    def test_no_internal_stat_text(self):
        lines = self.out["passive_lines"]
        self.assertGreater(len(lines), 1000)
        bad = [line for line in lines if line != am.clean_zh_line(line) or "base strength" in line]
        self.assertEqual(bad, [])

    def test_verify_explains_class_names(self):
        rows = {row.get("name") or row.get("input"): row for row in self.out["verify"]["ok"].get("unverified", [])}
        self.assertIn("职业", json.dumps(rows.get("女巫"), ensure_ascii=False))
        self.assertIn("升华", json.dumps(rows.get("深渊巫妖"), ensure_ascii=False))

    def test_reference_builds(self):
        for key in ("builds_class", "builds_skill"):
            out = self.out[key]["ok"]
            self.assertEqual(out["server"], am.LADDER_SERVER)
            self.assertIn("国服", out["note"])
        top = self.out["top_skill"]             # the witches' commonest skill with a Simplified name, asked by it
        self.assertTrue(top.get("name_zh_cn"), top)
        skill = self.out["builds_skill"]["ok"]
        self.assertEqual(skill["filters"]["main_skill_en"], top["name"])
        self.assertGreater(skill["total_matching"], 0)
        self.assertEqual(skill["builds"][0].get("main_skill_zh_cn"), top["name_zh_cn"])

    def test_version(self):
        out = self.out["version"]["ok"]
        self.assertIn("assistant", out)
        self.assertIn("datasets", out["data"])
        self.assertNotIn("update_data", json.dumps(out))


if __name__ == "__main__":
    unittest.main()
