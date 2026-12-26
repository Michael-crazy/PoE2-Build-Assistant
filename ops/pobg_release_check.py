"""Before a release: is the MCP data (the POBG fork's data/zh_cn/) generated from this release's PoB and terms?

    python -B ops/pobg_release_check.py                       # fails (exit 1) on any problem
    python -B ops/pobg_release_check.py --pobg DIR --engine DIR
    python -B ops/pobg_release_check.py --report              # prints the same, always exit 0
    python -B ops/pobg_release_check.py --if-new-version      # fails only when release/changelog.txt's newest
                                                              # version has no tag yet (a PR that releases)

The MCP data lives in the POBG fork, at sources/pobg.json's commit: data/zh_cn/manifest.json and the .jsonl
tables beside it, written by ops/pobg_data.py (the `pobg` step of ops/poe2db_update.py). --pobg is a checkout
of that commit (default $POBG_HOME; without either the check clones the pin into a temporary directory).
--engine is a PoB checkout (default: none; then the tree version is checked against the assistant's terms
only). A release is stopped when

  - the checkout is not at sources/pobg.json's commit, or has no readable manifest of a known format;
  - pob_commit is not sources/pob-branch.json's head (PoB was followed, the MCP data was not regenerated);
  - terms_version or pob_tree_version is not data/terms/pob-localization/passives.json's (the assistant's
    terms changed since, or the data was built from other terms);
  - tree_version is not the terms' pob_tree_version, or not PoB's latestTreeVersion (with --engine);
  - a required set is missing from `sets`;
  - a required table is missing or empty, a counted table's records do not match `counts`, or a table under
    data/zh_cn is not counted (edited by hand, half copied, or left from an older run).

The release workflow runs it in its plan job when it is about to publish, ops/release_build.py runs it with
the checkouts it builds from, and the test workflow runs it with --if-new-version.
"""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
DATA = Path("data/zh_cn")
MANIFEST = DATA / "manifest.json"
FORMATS = (1,)
TERMS = Path("data/terms/pob-localization/passives.json")
REQUIRED_SETS = ("passive_tree", "items", "currency", "kg", "catalog",
                 "skill_gems", "spirit_gems", "support_skill_gems")


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def records(path):
    """Records in a .jsonl table: its non-blank lines (CRLF from a Windows checkout counts the same)."""
    with open(path, encoding="utf-8") as handle:
        return sum(1 for line in handle if line.strip())


def short(value):
    return str(value)[:10] if value else "?"


def git_head(checkout):
    try:
        return subprocess.run(["git", "-C", str(checkout), "rev-parse", "HEAD"], check=True,
                              capture_output=True, text=True).stdout.strip()
    except (subprocess.CalledProcessError, OSError):
        return None


def fetch_pin(repository, commit, dest):
    """A checkout of the pinned POBG commit in `dest` (blobs fetched as the checkout needs them)."""
    subprocess.run(["git", "clone", "--quiet", "--filter=blob:none", "--no-checkout", repository, str(dest)],
                   check=True)
    subprocess.run(["git", "-C", str(dest), "checkout", "--quiet", commit], check=True)
    return Path(dest)


def latest_tree(engine):
    sys.path.insert(0, str(ROOT / "scripts"))
    import pob_localization  # noqa: E402
    return pob_localization.pob_tree_version(engine)


def check(root=ROOT, pobg=None, engine=None, commit=None):
    """(problems, summary) for the POBG checkout `pobg`: problems is a list of Chinese sentences, empty when
    the release may go. `commit`: the POBG commit the checkout must be at (default sources/pobg.json's;
    ops/pobg_follow.py passes its merge, which is not pinned yet)."""
    root, pobg = Path(root), Path(pobg)
    problems, summary = [], {}
    pin = commit or load_json(root / "sources/pobg.json")["commit"]
    head = git_head(pobg)
    if head is not None and head != pin:
        problems.append(f"核对的 POBG 检出在 {short(head)}，不是要发的 {short(pin)}（sources/pobg.json）")
    path = pobg / MANIFEST
    if not path.is_file():
        return problems + [f"POBG {short(pin)} 里没有 {MANIFEST.as_posix()}：先用 ops/pobg_data.py 生成 MCP 数据，"
                           "提交到 fork，再改 sources/pobg.json 的 commit"], summary
    try:
        manifest = load_json(path)
    except (OSError, ValueError) as error:
        return problems + [f"{MANIFEST.as_posix()} 读不了：{error}"], summary
    if not isinstance(manifest, dict) or manifest.get("format") not in FORMATS:
        found = manifest.get("format") if isinstance(manifest, dict) else "?"
        return problems + [f"{MANIFEST.as_posix()} 的 format {found} 不认识（认识 {list(FORMATS)}）"], summary
    summary.update({key: manifest.get(key) for key in
                    ("built_at", "pob_commit", "tree_version", "terms_version", "pob_tree_version")})

    pob = load_json(root / "sources/pob-branch.json")["head"]
    if manifest.get("pob_commit") != pob:
        problems.append(f"MCP 数据用 PoB {short(manifest.get('pob_commit'))} 生成，发版用的 PoB 是 {short(pob)}"
                        "（sources/pob-branch.json）：重新生成 data/zh_cn")
    gems = root / "sources/pob-gems.json"
    if gems.exists():
        index = pobg / "data/pob/gems.json"
        made = load_json(index)["pob"].get("commit") if index.exists() else None
        wanted = load_json(gems)["source"]["commit"]
        if made != wanted:
            problems.append(f"MCP 的 PoB 宝石索引（data/pob/gems.json）来自 PoB {short(made)}，助手的索引是 {short(wanted)}"
                            "：重新生成")
    terms = load_json(root / TERMS)
    for key in ("terms_version", "pob_tree_version"):
        if manifest.get(key) != terms.get(key):
            problems.append(f"MCP 数据的 {key} 是 {manifest.get(key)}，助手术语（{TERMS.as_posix()}）是 "
                            f"{terms.get(key)}：重新生成 data/zh_cn")
    tree = manifest.get("tree_version")
    if tree != terms.get("pob_tree_version"):
        problems.append(f"MCP 数据的天赋树是 {tree}，助手术语的天赋树是 {terms.get('pob_tree_version')}")
    if engine is not None:
        latest = latest_tree(engine)
        summary["latest_tree"] = latest
        if tree != latest:
            problems.append(f"MCP 数据的天赋树是 {tree}，PoB 最新天赋树是 {latest}（GameVersions.lua）")

    sets = manifest.get("sets")
    sets = set(sets) if isinstance(sets, (list, dict)) else set()
    missing_sets = [name for name in REQUIRED_SETS if name not in sets]
    if missing_sets:
        problems.append("manifest 的 sets 缺少 " + "、".join(missing_sets))

    counts = manifest.get("counts")
    if not isinstance(counts, dict) or not counts:
        problems.append("manifest 没有 counts（各表的记录数）")
        counts = {}
    data = pobg / DATA
    present = {p.relative_to(data).as_posix() for p in data.rglob("*.jsonl") if p.is_file()}
    missing = sorted(name for name in counts if name not in present)
    extra = sorted(present - set(counts))
    wrong, empty = [], []
    for name in sorted(set(counts) & present):
        found = records(data / name)
        if found != counts[name]:
            wrong.append(f"{name}（清单 {counts[name]}，实际 {found}）")
        elif not found:
            empty.append(name)
    for label, names in (("缺少", missing), ("多出（没记在 counts）", extra), ("记录数和清单不符", wrong),
                         ("是空的", empty)):
        if names:
            problems.append(f"data/zh_cn 里{label}的表 {len(names)} 个：" + "、".join(names[:8])
                            + ("…" if len(names) > 8 else ""))
    summary["tables"] = len(counts)
    summary["records"] = sum(n for n in counts.values() if isinstance(n, int))
    return problems, summary


def release_pending(root=ROOT):
    """True when release/changelog.txt's newest version has no tag on origin yet (merging releases it)."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import release_plan  # noqa: E402
    version = release_plan.changelog_version(Path(root) / "release/changelog.txt")
    try:
        tags = release_plan.remote_tags()
    except (subprocess.CalledProcessError, OSError) as error:
        print(f"[pobg-check] 查不到 origin 的 tag（{error}），按要发版处理", file=sys.stderr)
        return True
    return f"v{version}" not in tags


def run(root, pobg, engine):
    if pobg is not None:
        return check(root, pobg, engine)
    pin = load_json(Path(root) / "sources/pobg.json")
    with tempfile.TemporaryDirectory(prefix="pobg-check-") as tmp:
        try:
            checkout = fetch_pin(pin["repository"], pin["commit"], Path(tmp) / "pobg")
        except (subprocess.CalledProcessError, OSError) as error:
            return [f"取不到 POBG {short(pin['commit'])}（{pin['repository']}）：{error}"], {}
        return check(root, checkout, engine)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--report", action="store_true", help="只报告，不因问题失败")
    mode.add_argument("--if-new-version", action="store_true",
                      help="只有 changelog 最新版本还没有 tag（合并就会发版）时才因问题失败")
    parser.add_argument("--pobg", type=Path, default=os.environ.get("POBG_HOME") or None,
                        help="sources/pobg.json 固定提交的 POBG 检出（默认 $POBG_HOME，都没有就临时克隆）")
    parser.add_argument("--engine", type=Path, help="PoB 检出，用来核对最新天赋树版本")
    parser.add_argument("--root", type=Path, default=ROOT, help="助手仓库根目录（测试用）")
    args = parser.parse_args(argv)
    problems, summary = run(args.root, args.pobg, args.engine)
    print(json.dumps({"ok": not problems, "problems": problems, **summary}, ensure_ascii=False, indent=2))
    if not problems:
        return 0
    if args.report:
        return 0
    if args.if_new_version and not release_pending(args.root):
        print("[pobg-check] changelog 没有新版本，这次不发版：只报告", file=sys.stderr)
        return 0
    print("[pobg-check] MCP 数据和这次发版对不上，不能发版", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
