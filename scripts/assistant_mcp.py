"""assistant_mcp.py — the PoE2 Build Assistant's MCP server: POBG's data and build tools, hosted by the assistant.

The package starts it from PoB/pobg/run_pobg.py, which puts POBG (src/) and its lib/ on sys.path. The
server keeps POBG's name, "pobg", so the client settings users already made keep working. From a
checkout of this repository:

    POBG_HOME=<a POBG checkout> python scripts/assistant_mcp.py

What changes against POBG's own server (sources/pobg-service.md):

- the tools that update POBG's data or run the user's own Path of Building are left out (the data
  comes with the assistant; the assistant's PoB engine calculates), see REMOVED_TOOLS;
- `version` says which assistant, pinned PoB and data the answers come from;
- class and ascendancy names are the 1.0 Simplified Chinese ones from the assistant's own data
  (决斗者, 暗影, 深渊巫妖 ...), passive lines lose the internal stat ids poe2db glues to some of them,
  and reference_builds takes Simplified names, filters base classes by their ascendancies, gives
  Simplified names back and says the ladder is the international one.

POBG is imported only by build_server(), so this module (its tables and helpers) imports without it.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent            # the repository root, or PoB/backend in the package
POB = BACKEND.parent             # PoB/ in the package (holds 版本.json)
TERMS = BACKEND / "data" / "terms"
PASSIVES = TERMS / "pob-localization" / "passives.json"
GEM_FILES = tuple(TERMS / "poe2db-1.0" / f"{kind}_gems.json" for kind in ("skill", "spirit", "support"))

SERVER_NAME = "pobg"
# POBG tools the assistant does not offer, and why. Removing a name POBG no longer has is not an
# error, but the tool list test (scripts/test_assistant_mcp.py) fails on any change of the list.
REMOVED_TOOLS = {
    "update_data": "数据随助手发版更新，MCP 自己抓会和助手、PoB 的数据分叉",
    "refresh_gem": "同上",
    "data_status": "由 version 代替",
    "pob_check": "用户自己的 PoB 无界面检查，和助手的常驻 PoB 引擎重复",
    "pob_check_settings": "同上",
}
REMOVED_PROMPTS = ("update",)
ENGINE_TOOLS = ("pob_current_build", "pob_calculate")    # only with the assistant's PoB engine configured
# Every tool the server offers with the engine configured. A new upstream tool fails the test until it
# is added here (kept) or to REMOVED_TOOLS.
TOOLS = (
    "campaign_by", "campaign_stages", "codex_guides", "currency_by", "explain_keyword", "export_pob",
    "gems_by", "get_area", "get_currency", "get_gem", "get_item", "get_passive", "get_quest",
    "items_by", "lookup_entity", "modifiers_for", "passives_with_stat", "path_to", "pob_calculate",
    "pob_current_build", "reference_builds", "search_string", "supports_for", "verify_build",
    "version", "waystone_mods", "build_workflow",
)
PROMPTS = ("build_guide", "status")

# Names players use that the data does not (the data's own names, both scripts, come from PASSIVES).
NICKNAMES = {"武僧": "Monk", "僧侣": "Monk", "女术士": "Sorceress", "女术者": "Sorceress"}
LADDER_SERVER = "国际服"
LADDER_NOTE = ("参考流派来自 poe.ninja 的国际服天梯快照（{league}，{date}）。国服没有公开的天梯排行，"
               "国服流行的打法可能不同。职业、技能和天赋名已换成国服简体名，查不到的保留英文。")
VERSION_NOTE = "MCP 的数据随 PoE2 助手一起更新（PoB 检查更新时一起下载），这里不单独更新。"

# poe2db glues the ids of hidden stats to some Chinese passive lines ("+5 任意属性base strength 5 base
# dexterity 5 ..."): a lower-case ASCII tail right after a Chinese character or "%". Whole lines that
# are only such ids ("can see monster categories [1]") have no text in the game.
_ID_TAIL = re.compile(r"(?<=[^\x00-\x7f%])\s*[a-z][a-z0-9_ %.\[\]-]*$|(?<=%)[a-z][a-z0-9_ %.\[\]-]*$")
_ID_LINE = re.compile(r"[a-z][a-zA-Z0-9_ %.\[\]-]*")
_WORD = re.compile(r"[a-z]{3,}")


# ---------------------------------------------------------------------------
# TABLES FROM THE ASSISTANT'S DATA
# ---------------------------------------------------------------------------


def clean_zh_line(line: str | None) -> str | None:
    """A Chinese passive line without the hidden stat ids poe2db glues to it; None when nothing is left."""
    if not line:
        return line
    if not re.search(r"[^\x00-\x7f]", line):
        return None if _ID_LINE.fullmatch(line) and _WORD.search(line) and (" " in line or "_" in line) else line
    found = _ID_TAIL.search(line)
    if found and _WORD.search(found.group(0)):
        line = line[:found.start()].rstrip()
    return line or None


def _read(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


class Names:
    """Simplified Chinese names of the assistant's 1.0 data: classes, ascendancies, gems, keystones."""

    def __init__(self, passives: Path = PASSIVES, gem_files: tuple[Path, ...] = GEM_FILES) -> None:
        doc = _read(passives)
        self.classes = {en: row.get("zh_hans") for en, row in (doc.get("classes") or {}).items()}
        self.ascendancies = {en: row.get("zh_hans") for en, row in (doc.get("ascendancies") or {}).items()}
        self.aliases: dict[str, str] = {}
        for table in ("classes", "ascendancies"):
            for en, row in (doc.get(table) or {}).items():
                for alias in (en, row.get("zh_hans"), row.get("zh_hant")):
                    if alias:
                        self.aliases.setdefault(alias.casefold(), en)
        for alias, en in NICKNAMES.items():
            self.aliases.setdefault(alias.casefold(), en)
        self.keystones = {row["en"]: row["zh_hans"] for row in (doc.get("nodes") or {}).values()
                          if row.get("kind") == "keystone" and row.get("en") and row.get("zh_hans")}
        self.gems_zh: dict[str, str] = {}
        self.gems_en: dict[str, str] = {}
        for path in gem_files:
            for row in (_read(path).get("gems") or {}).values():
                if row.get("en") and row.get("zh_hans"):
                    self.gems_zh.setdefault(row["en"], row["zh_hans"])
                    self.gems_en.setdefault(row["zh_hans"], row["en"])

    def english_class(self, name: str | None) -> str | None:
        """English class or ascendancy for any of its names; None when it is neither."""
        return self.aliases.get((name or "").strip().casefold())

    def class_zh(self, en: str | None) -> str | None:
        return self.classes.get(en) or self.ascendancies.get(en) if en else None

    def is_base_class(self, en: str | None) -> bool:
        return en in self.classes


def assistant_version(pob: Path = POB, backend: Path = BACKEND) -> dict:
    """The assistant's version and pins: 版本.json in the package, the repository's files otherwise."""
    packaged = _read(pob / "版本.json")
    if packaged:
        keep = ("version", "date", "pob_commit", "ee2_commit", "pobg_commit", "project_commit")
        return {"assistant": {k: packaged.get(k) for k in keep}, "packaged": True}
    version = date = None
    changelog = backend / "release" / "changelog.txt"
    try:
        for line in changelog.read_text(encoding="utf-8").splitlines():
            found = re.fullmatch(r"VERSION\[(\d+\.\d+\.\d+)\]\[(.+)\]", line.strip())
            if found:
                version, date = found.groups()
                break
    except OSError:
        pass
    sources = backend / "sources"
    return {"assistant": {"version": version, "date": date,
                          "pob_commit": _read(sources / "pob-branch.json").get("head"),
                          "ee2_commit": _read(sources / "ee2.json").get("head"),
                          "pobg_commit": _read(sources / "pobg.json").get("commit")},
            "packaged": False}


def data_version(status: dict, data_dir: str | None = None) -> dict:
    """What the MCP data is: the generated set's manifest when POBG_DATA_DIR names one, plus POBG's
    own summary (tree version, records and fetch date per data set; no paths, nothing about updating)."""
    out: dict = {}
    if data_dir:
        manifest = _read(Path(data_dir) / "manifest.json")
        if manifest:
            out["manifest"] = {k: v for k, v in manifest.items() if not isinstance(v, (dict, list))}
    catalog = status.get("catalog") or {}
    out["tree_version"] = catalog.get("pob2_tree_version")
    out["datasets"] = [{k: row.get(k) for k in ("name", "records", "newest_fetched_at", "league") if row.get(k)}
                       for row in status.get("datasets") or []]
    return out


# ---------------------------------------------------------------------------
# THE SERVER
# ---------------------------------------------------------------------------


def _pobg_on_path() -> None:
    home = os.environ.get("POBG_HOME")
    if home and home not in sys.path:
        sys.path.insert(0, home)


def _rewrite(text: str) -> str:
    """POBG's instructions and workflow without the removed tools; version in data_status's place."""
    text = re.sub(r"Use refresh_gem only when [^.]*\(check fetched_at\)\. ", "", text)
    text = re.sub(r"Then, only if pob_check_settings says on, .*?their own Path of Building\)\. ", "", text,
                  flags=re.S)
    text = re.sub(r"data_status reports what the local data holds.*?with exactly one scope\.",
                  "version says which assistant, Path of Building and data the answers come from; the data is "
                  "updated with the assistant, not by the tools.", text, flags=re.S)
    text = re.sub(r"\n10\. Optional second check with the user's own Path of Building:.*?not available there\.",
                  "", text, flags=re.S)
    return text.replace("call reference_builds to say how the draft differs from what ladder characters run",
                        "call reference_builds to say how the draft differs from what international ladder "
                        "characters run")


def build_server(names: Names | None = None):
    """POBG's server object with the assistant's changes (module docstring). Call once per process."""
    _pobg_on_path()
    os.environ.setdefault("POBG_ZH", "cn")
    from src.tools import build_tools as pobg_tools
    from src.tools import build_workflow, mcp_server
    from src.tools.lookup import BadArgument

    names = names or Names()

    class Lookup(mcp_server.LookupService):
        """POBG's data, with the assistant's class names and clean Chinese passive lines."""

        def __init__(self, *args, **kwargs) -> None:
            super().__init__(*args, **kwargs)
            for alias, english in names.aliases.items():
                self._class_aliases.setdefault(alias, english)
            for node in self.passives.values():
                if node.get("stats_zh_tw"):
                    node["stats_zh_tw"] = [line for line in map(clean_zh_line, node["stats_zh_tw"]) if line]
            for row in self.stat_rows:
                if row.get("text_zh_tw"):
                    row["text_zh_tw"] = clean_zh_line(row["text_zh_tw"])

    class Tools(mcp_server.BuildTools):
        def _class_and_ascendancy(self, class_name, ascendancy):
            try:
                return super()._class_and_ascendancy(class_name, ascendancy)
            except BadArgument as exc:
                raise BadArgument(self._class_problem(class_name, ascendancy) or str(exc)) from exc

        def _class_problem(self, class_name, ascendancy) -> str | None:
            starts = self._class_starts()
            have = "、".join(f"{names.class_zh(c) or c}（{c}）" for c in sorted(starts))
            for asked in (class_name, ascendancy):
                english = names.english_class(asked)
                if not english:
                    continue
                info = self.lookup.class_info(english)
                if (info is None or info["class"] not in starts
                        or (info["ascendancy"] and info["ascendancy"] not in self._ascendancy_starts())):
                    kind = "职业" if names.is_base_class(english) else "升华"
                    return (f"{asked}（{english}）是 1.0 的{kind}，但 MCP 现在的天赋数据里还没有它的天赋树，"
                            f"数据更新后才能用。现在能用的职业：{have}")
            if names.english_class(class_name) is None and self.lookup.class_info(class_name) is None:
                return f"不认识的职业 {class_name!r}。能用的职业：{have}"
            return None

        def unverified_entry(self, name, expected):
            entry = super().unverified_entry(name, expected)
            english = names.english_class(name)
            if expected == "passive" and english:
                if names.is_base_class(english):
                    entry["reason"] = (f"{name} 是职业（{english}），不是天赋：职业放在 path_to / export_pob 的 "
                                       "class_name")
                else:
                    entry["reason"] = (f"{name} 是升华（{english}），不是天赋：升华放在 path_to / export_pob 的 "
                                       "ascendancy")
            return entry

        def reference_builds(self, class_name=None, main_skill=None, limit=5, lang=None):
            limit = pobg_tools._limit(limit)
            pobg_tools._cap(class_name, "class_name")
            pobg_tools._cap(main_skill, "main_skill")
            class_name = pobg_tools.clean_text(class_name) or None if class_name else None
            main_skill = pobg_tools.clean_text(main_skill) or None if main_skill else None
            lang = pobg_tools._lang(lang) or ("zh-tw" if pobg_tools.is_cjk(f"{class_name or ''}{main_skill or ''}")
                                              else "en")
            rows, skipped = self._load_builds()
            wanted = self._ladder_classes(class_name) if class_name else None
            skill = self._ladder_skill(main_skill).casefold() if main_skill else None
            hits = [r for r in rows
                    if (wanted is None or str(r.get("class") or "").casefold() in wanted)
                    and (skill is None or str(r.get("main_skill") or "").casefold() == skill)]
            hits.sort(key=lambda r: (not isinstance(r.get("rank"), int),
                                     r.get("rank") if isinstance(r.get("rank"), int) else 0))
            source = self.ladder_source(lang)
            source["label"] = f"{source['label']} · {LADDER_SERVER}"
            result = {
                "server": LADDER_SERVER,
                "note": LADDER_NOTE.format(league=source["league"], date=source["fetched_at"]),
                "filters": {"class_name": class_name, "main_skill": main_skill,
                            **({"main_skill_en": self._ladder_skill(main_skill)} if main_skill else {})},
                "total_matching": len(hits),
                "league": source["league"],
                "builds": [self._ladder_row(r) for r in hits[:limit]],
                "common": {
                    "main_skills": self._named(pobg_tools._most_common(r.get("main_skill") for r in hits), "gem"),
                    "other_gems": self._named(pobg_tools._most_common(g for r in hits for g in pobg_tools._others(r)),
                                              "gem"),
                    "keystones": self._named(pobg_tools._most_common(
                        k for r in hits for k in pobg_tools._strings(r.get("keystones"))), "keystone"),
                },
                "source": {k: source[k] for k in ("label", "url", "fetched_at")},
                "source_markdown": pobg_tools.render_ladder_source(source, lang, total=len(hits)),
                "skipped_lines": skipped,
            }
            if not hits:
                result["available_classes"] = self._named(pobg_tools._most_common((r.get("class") for r in rows), 50),
                                                          "class")
            return result

        def _ladder_classes(self, class_name: str) -> set[str]:
            """The class names a ladder row may carry for `class_name`: rows name ascendancies only, so a
            base class stands for itself and all its ascendancies."""
            english = names.english_class(class_name) or self.lookup.canonical_class(class_name)
            wanted = {english.casefold()}
            for cls in (self.lookup.classes_doc or {}).get("classes", []):
                if cls["name"].casefold() == english.casefold():
                    wanted |= {asc["name"].casefold() for asc in cls.get("ascendancies", [])}
            return wanted

        def _ladder_skill(self, main_skill: str) -> str:
            try:
                return self.lookup._resolve(main_skill, pobg_tools.GEM_KINDS)["name_en"]
            except pobg_tools.NotFound:
                return names.gems_en.get(main_skill, main_skill)

        def _zh(self, name: str, kind: str) -> str | None:
            if kind == "class":
                return names.class_zh(name)
            if kind == "keystone":
                return names.keystones.get(name)
            if name in names.gems_zh:
                return names.gems_zh[name]
            try:
                return self.lookup._resolve(name, pobg_tools.GEM_KINDS).get("name_zh_tw")
            except pobg_tools.LookupFailed:
                return None

        def _named(self, rows: list[dict], kind: str) -> list[dict]:
            return [{**row, "name_zh_cn": self._zh(row["name"], kind)} for row in rows]

        def _ladder_row(self, row: dict) -> dict:
            out = {k: row.get(k) for k in pobg_tools.BUILD_FIELDS}
            out["class_zh_cn"] = self._zh(row.get("class") or "", "class")
            out["main_skill_zh_cn"] = self._zh(row.get("main_skill") or "", "gem")
            out["skill_gems_zh_cn"] = [self._zh(g, "gem") or g for g in pobg_tools._strings(row.get("skill_gems"))]
            out["keystones_zh_cn"] = [self._zh(k, "keystone") or k for k in pobg_tools._strings(row.get("keystones"))]
            return out

    mcp_server.LookupService = Lookup        # service() and build_tools() look these names up at each call
    mcp_server.BuildTools = Tools
    server = mcp_server.server
    for name in REMOVED_TOOLS:
        try:
            server.remove_tool(name)
        except Exception:       # POBG no longer has it: the tool list test says so
            pass
    for name in REMOVED_PROMPTS:
        try:
            server.remove_prompt(name)
        except Exception:
            pass

    def version() -> dict:
        """Which PoE2 Build Assistant version, pinned Path of Building commit and data the answers come
        from: the assistant's version and date, its PoB, EE2 and POBG commits, the passive tree version
        and, per data set, the record count and when it was fetched or generated. The data is updated
        with the assistant (PoB's update check), never by these tools."""
        out = assistant_version()
        out["data"] = data_version(mcp_server.maintenance().status(), os.environ.get("POBG_DATA_DIR"))
        out["pobg_version"] = mcp_server.__version__
        out["note"] = VERSION_NOTE
        return out

    server.tool(title="Assistant, PoB and data version", annotations=mcp_server.READ_ONLY)(
        mcp_server._user_errors(version))

    try:
        server.remove_prompt("status")
    except Exception:
        pass

    @server.prompt()
    def status() -> str:
        """Show which assistant, Path of Building and data version the answers come from."""
        return ("Call the version tool and show the user, in Simplified Chinese: the assistant version and date, "
                "the pinned Path of Building commit, the passive tree version and, per data set, the number of "
                "records and when it was fetched or generated. Say that the data is updated together with the "
                "PoE2 Build Assistant (PoB's update check), not from here.")

    low = server._lowlevel_server
    low.instructions = _rewrite(low.instructions or "")
    build_workflow.BUILD_WORKFLOW = _rewrite(build_workflow.BUILD_WORKFLOW)
    build_workflow.SERVER_INSTRUCTIONS = _rewrite(build_workflow.SERVER_INSTRUCTIONS)
    return server


def main() -> None:
    build_server().run("stdio")


if __name__ == "__main__":
    main()
