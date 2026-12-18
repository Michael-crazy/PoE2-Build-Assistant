"""Before a release: is the MCP data (data/pobg/) generated from this release's PoB and assistant data?

    python -B ops/pobg_release_check.py                  # fails (exit 1) on any problem
    python -B ops/pobg_release_check.py --report         # prints the same, always exit 0
    python -B ops/pobg_release_check.py --if-new-version # fails only when release/changelog.txt's newest
                                                         # version has no tag yet (a PR that releases)

data/pobg/manifest.json is written by the `pobg` step of ops/poe2db_update.py. A release is stopped when

  - the manifest is missing or unreadable, or its schema is not one this check knows;
  - pob_commit is not sources/pob-branch.json's head (PoB was followed, the MCP data was not regenerated);
  - pobg_commit is not sources/pobg.json's commit (POBG's collectors, and so the table formats, changed);
  - an input (assistant data the generator read) changed since: its sha1 is no longer the recorded one;
  - a generated file is missing, extra, or its sha1 is not the recorded one (edited by hand, half copied);
  - a coverage category is below its minimum (COVERAGE_MIN, found / expected; see the manifest's
    `coverage`, written by the coverage test of the generator).

sha1 is of the file's bytes; a Windows checkout that turned LF into CRLF still matches (the check tries the
bytes with CRLF back to LF). The release workflow runs it in its plan job when it is about to publish,
ops/release_build.py runs it before building, and the test workflow runs it with --if-new-version.
"""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
DATA = Path("data/pobg")
MANIFEST = DATA / "manifest.json"
SCHEMAS = (1,)
# found / expected per coverage category; a category the manifest has and this table does not uses DEFAULT.
DEFAULT_COVERAGE = 0.99
COVERAGE_MIN = {
    "classes": 1.0,          # every base class and ascendancy, 深渊巫妖 included
    "ascendancies": 1.0,
}
REQUIRED_COVERAGE = ("gems", "uniques", "bases", "notables", "keystones", "currency", "classes", "ascendancies")
SHA1 = re.compile(r"[0-9a-f]{40}")


def sha1_matches(path, expected):
    """True when the file's sha1 is `expected`, as written or with CRLF turned back into LF."""
    data = path.read_bytes()
    if hashlib.sha1(data).hexdigest() == expected:
        return True
    return b"\r\n" in data and hashlib.sha1(data.replace(b"\r\n", b"\n")).hexdigest() == expected


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def coverage_min(category):
    return COVERAGE_MIN.get(category, DEFAULT_COVERAGE)


def check(root=ROOT):
    """(problems, summary): problems is a list of Chinese sentences, empty when the release may go."""
    root = Path(root)
    problems, summary = [], {}
    path = root / MANIFEST
    if not path.is_file():
        return [f"没有 {MANIFEST.as_posix()}：先运行 ops/poe2db_update.py 的 pobg 步骤生成 MCP 数据"], summary
    try:
        manifest = load_json(path)
    except (OSError, ValueError) as error:
        return [f"{MANIFEST.as_posix()} 读不了：{error}"], summary
    if not isinstance(manifest, dict) or manifest.get("schema") not in SCHEMAS:
        return [f"{MANIFEST.as_posix()} 的 schema {manifest.get('schema') if isinstance(manifest, dict) else '?'} "
                f"不认识（认识 {list(SCHEMAS)}）"], summary
    summary.update({key: manifest.get(key) for key in ("generated_at", "pob_commit", "pobg_commit", "command")})

    pob = load_json(root / "sources/pob-branch.json")["head"]
    if manifest.get("pob_commit") != pob:
        problems.append(f"MCP 数据用 PoB {str(manifest.get('pob_commit'))[:10]} 生成，发版用的 PoB 是 {pob[:10]}"
                        "（sources/pob-branch.json）：重新生成 data/pobg")
    pobg = load_json(root / "sources/pobg.json")["commit"]
    if manifest.get("pobg_commit") != pobg:
        problems.append(f"MCP 数据用 POBG {str(manifest.get('pobg_commit'))[:10]} 生成，发版用的 POBG 是 {pobg[:10]}"
                        "（sources/pobg.json）：重新生成 data/pobg")

    inputs = manifest.get("inputs")
    if not isinstance(inputs, dict) or not inputs:
        problems.append("manifest 没有 inputs（生成时读的助手数据）")
        inputs = {}
    changed = []
    for name, sha in sorted(inputs.items()):
        source = root / name
        if not SHA1.fullmatch(str(sha)) or not source.is_file() or not sha1_matches(source, sha):
            changed.append(name)
    if changed:
        problems.append(f"助手数据在生成 MCP 数据之后改过（{len(changed)} 个）：" + "、".join(changed[:8])
                        + ("…" if len(changed) > 8 else "") + "：重新生成 data/pobg")
    summary["inputs"] = len(inputs)

    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        problems.append("manifest 没有 files（生成的文件清单）")
        files = {}
    data = root / DATA
    present = {p.relative_to(data).as_posix() for p in data.rglob("*") if p.is_file()} - {MANIFEST.name}
    missing = sorted(set(files) - present)
    extra = sorted(present - set(files))
    wrong = sorted(name for name in set(files) & present
                   if not SHA1.fullmatch(str((files[name] or {}).get("sha1", "")))
                   or not sha1_matches(data / name, files[name]["sha1"]))
    for label, names in (("缺少", missing), ("多出", extra), ("内容和清单不符", wrong)):
        if names:
            problems.append(f"data/pobg 里{label}的文件 {len(names)} 个：" + "、".join(names[:8])
                            + ("…" if len(names) > 8 else ""))
    summary["files"] = len(files)

    coverage = manifest.get("coverage")
    if not isinstance(coverage, dict):
        problems.append("manifest 没有 coverage（覆盖率）")
        coverage = {}
    summary["coverage"] = {}
    for category in REQUIRED_COVERAGE:
        if category not in coverage:
            problems.append(f"覆盖率缺少 {category}")
    for category, numbers in sorted(coverage.items()):
        try:
            expected, found = int(numbers["expected"]), int(numbers["found"])
        except (KeyError, TypeError, ValueError):
            problems.append(f"覆盖率 {category} 的格式不对：{numbers}")
            continue
        ratio = found / expected if expected else 0.0
        summary["coverage"][category] = f"{found}/{expected} ({ratio:.1%})"
        if expected <= 0:
            problems.append(f"覆盖率 {category} 的总数是 {expected}")
        elif ratio < coverage_min(category):
            problems.append(f"覆盖率 {category} {found}/{expected}（{ratio:.1%}）低于 {coverage_min(category):.0%}")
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


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--report", action="store_true", help="只报告，不因问题失败")
    mode.add_argument("--if-new-version", action="store_true",
                      help="只有 changelog 最新版本还没有 tag（合并就会发版）时才因问题失败")
    parser.add_argument("--root", type=Path, default=ROOT, help="仓库根目录（测试用）")
    args = parser.parse_args(argv)
    problems, summary = check(args.root)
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
