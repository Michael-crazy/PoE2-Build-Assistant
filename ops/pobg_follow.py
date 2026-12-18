#!/usr/bin/env python3
"""Follow upstream POBG (GGaryyy/POBG) into the fork the package uses, the same steps every time.

    python3 -B ops/pobg_follow.py status
    python3 -B ops/pobg_follow.py merge --work /tmp/pobg-follow [--python python3] [--push] [--pin]

sources/pobg.json names the fork (`repository`, `branch`, `commit`: what releases build) and its upstream
(`upstream`, `upstream_branch`, `upstream_base`: the upstream commit last merged into the fork).

`status` prints whether upstream has commits the fork has not merged (exit 0 either way; JSON).
ops/upstream_watch.py's daily `check` runs it and notifies once per new upstream commit.

`merge`:
  1. clones the fork's `branch` (it must contain `commit`) and fetches upstream's `upstream_branch`;
  2. merges upstream into it (a merge commit, nothing rewritten). A conflict stops here (exit 2) with the
     files in conflict: resolve them by hand in <work>/pobg, then run `merge` again with --resume;
  3. checks the merge (exit 1 when one fails; report in <work>/report.md and <work>/report.json):
     - pytest: POBG's own tests, compared with the same tests at `commit` (only new failures count);
     - tools: scripts/test_assistant_mcp.py against the merge. Its tool list test fails when upstream added
       or removed a tool: sort it into assistant_mcp.TOOLS or REMOVED_TOOLS (a decision for Michael);
     - package: ops/test_pobg_service.py, the packaged server started over stdio on data/pobg;
     - data: ops/pobg_release_check.py's table formats, by regenerating data/pobg with the merge
       (DATA_COMMAND) into <work>/data and comparing with the committed files: a different table means
       the collectors changed, so the PR has to commit the regenerated data/pobg;
     - requirements: uv.lock's versions against sources/pobg.json `requirements`; changes are listed,
       new packages are reported (they need adding by hand, with the Windows wheels checked);
  4. with --push, only when every check passed: pushes the merge to the fork as a new branch
     claude/pobg-follow-<upstream commit> (never a force push; the fork's `branch` is fast-forwarded to
     it after the PR is merged, by a normal push);
  5. with --pin: writes the new commit, upstream_base and changed requirement versions into
     sources/pobg.json of this checkout, for the PR.

The data under POBG's own data/ is not used by the package (data/pobg is generated from the
assistant's data), so upstream data commits only matter through the data check.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tomllib

ROOT = Path(__file__).resolve().parents[1]
PIN_FILE = ROOT / "sources/pobg.json"
# Regenerates data/pobg from a POBG checkout into an out-root (ops/poe2db_update.py's pobg step).
# {pobg} and {out} are filled in; the pages come from the local PoE2DB cache (no network).
DATA_COMMAND = ("ops/poe2db_update.py", "--offline", "--only", "pobg", "--pobg", "{pobg}", "--out-root", "{out}")
FAILED = re.compile(r"^(?:FAILED|ERROR) (\S+)")


def log(message):
    print(f"[pobg-follow] {message}", file=sys.stderr, flush=True)


def git(repo, *args, check=True, capture=True):
    result = subprocess.run(["git", "-C", str(repo), *map(str, args)], text=True, capture_output=capture)
    if check and result.returncode:
        raise SystemExit(f"git {' '.join(map(str, args[:3]))} 失败：{(result.stderr or '').strip()[-500:]}")
    return result.stdout.strip() if capture else ""


def load_pin(path=PIN_FILE):
    pin = json.loads(Path(path).read_text(encoding="utf-8"))
    for key in ("repository", "branch", "commit", "upstream", "upstream_branch", "upstream_base"):
        if not pin.get(key):
            raise SystemExit(f"{path} 缺少 {key}")
    return pin


def remote_head(url, branch):
    out = subprocess.run(["git", "ls-remote", url, f"refs/heads/{branch}"], text=True, capture_output=True,
                         check=True).stdout.split()
    if not out:
        raise SystemExit(f"{url} 没有分支 {branch}")
    return out[0]


def status(pin, head=None):
    """{"upstream_head", "upstream_base", "new": bool} (no clone: one ls-remote)."""
    head = head or remote_head(pin["upstream"], pin["upstream_branch"])
    return {"upstream": pin["upstream"], "upstream_branch": pin["upstream_branch"], "upstream_head": head,
            "upstream_base": pin["upstream_base"], "fork_commit": pin["commit"], "new": head != pin["upstream_base"]}


# -- requirements ------------------------------------------------------------------------------------
def lock_versions(text):
    """{normalised name: version} of a uv.lock."""
    return {normalise(p["name"]): p["version"] for p in tomllib.loads(text).get("package", [])
            if "name" in p and "version" in p}


def normalise(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def requirement_changes(requirements, old_lock, new_lock):
    """(changed {name: (old, new)}, added [names], removed [names]) between two uv.lock texts, limited to
    the packages the pin installs for changes; added/removed are packages new to or gone from the lock."""
    old, new = lock_versions(old_lock), lock_versions(new_lock)
    pinned = {normalise(r.split("==")[0]): r.split("==")[1] for r in requirements}
    changed = {name: (pinned[name], new[name]) for name in pinned if name in new and new[name] != pinned[name]}
    project = None
    for package in tomllib.loads(new_lock).get("package", []):
        if package.get("source", {}).get("virtual") or package.get("source", {}).get("editable"):
            project = normalise(package["name"])
    added = sorted(set(new) - set(old) - {project})
    removed = sorted(name for name in set(old) - set(new) if name in pinned)
    return changed, added, removed


def apply_requirements(requirements, changed, removed=()):
    out = []
    for line in requirements:
        name = normalise(line.split("==")[0])
        if name in removed:
            continue
        out.append(f"{line.split('==')[0]}=={changed[name][1]}" if name in changed else line)
    return out


# -- checks ------------------------------------------------------------------------------------------
def failures(output):
    return sorted({m.group(1) for line in output.splitlines() if (m := FAILED.match(line.strip()))})


def run_pytest(python, checkout, log_file):
    result = subprocess.run([python, "-m", "pytest", "-q", "-rfE", "-p", "no:cacheprovider"], cwd=checkout,
                            text=True, capture_output=True)
    log_file.write_text(result.stdout + result.stderr, encoding="utf-8")
    tail = (result.stdout.strip().splitlines() or [""])[-1]
    return result.returncode, failures(result.stdout), tail


def run_unittest(python, folder, pattern, env, log_file):
    result = subprocess.run([python, "-B", "-m", "unittest", "discover", "-s", folder, "-p", pattern, "-v"],
                            cwd=ROOT, env=env, text=True, capture_output=True)
    log_file.write_text(result.stdout + result.stderr, encoding="utf-8")
    tail = (result.stderr.strip().splitlines() or [""])[-1]
    skipped = "skipped=" in tail
    return result.returncode == 0, tail, skipped


def sha1(path):
    return hashlib.sha1(path.read_bytes()).hexdigest()


def compare_data(committed, generated):
    """Names of files that differ between two data/pobg folders (manifest.json aside: it has a date)."""
    def files(root):
        return {p.relative_to(root).as_posix(): p for p in root.rglob("*") if p.is_file()} if root.is_dir() else {}
    a, b = files(committed), files(generated)
    names = (set(a) | set(b)) - {"manifest.json"}
    return sorted(n for n in names if n not in a or n not in b or sha1(a[n]) != sha1(b[n]))


def checks(work, merged, base, pin, python, skip=()):
    """[{name, ok, detail}] for the merge in `merged` (base: a checkout of the pin commit)."""
    results = []
    logs = work / "logs"
    logs.mkdir(parents=True, exist_ok=True)

    def add(name, ok, detail):
        results.append({"name": name, "ok": ok, "detail": detail})
        log(f"{'通过' if ok else '没过'} {name}：{detail}")

    if "pytest" not in skip:
        code, new_failures, tail = run_pytest(python, merged, logs / "pytest-merge.log")
        if code == 0:
            add("pytest", True, tail)
        elif not new_failures:
            add("pytest", False, f"pytest 没跑起来（exit {code}），见 logs/pytest-merge.log")
        else:
            _, old_failures, _ = run_pytest(python, base, logs / "pytest-base.log")
            fresh = sorted(set(new_failures) - set(old_failures))
            add("pytest", not fresh, f"{tail}；合并前就失败的 {len(set(new_failures) & set(old_failures))} 个不算"
                + (f"，新失败：{', '.join(fresh[:10])}" if fresh else ""))
    env = {**{k: v for k, v in os.environ.items() if not k.startswith("POBG_")}, "POBG_HOME": str(merged),
           "POBG_PYTHON": python, "POB_ENGINE": "/nonexistent"}
    for name, folder, pattern in (("tools", "scripts", "test_assistant_mcp.py"),
                                  ("package", "ops", "test_pobg_service.py")):
        if name in skip:
            continue
        ok, tail, skipped = run_unittest(python, folder, pattern, env, logs / f"{name}.log")
        add(name, ok and not skipped, tail + ("（被跳过：这个 Python 缺 POBG 的依赖）" if skipped else ""))
    if "data" not in skip:
        if not (ROOT / "data/pobg").is_dir():
            add("data", False, "仓库里还没有 data/pobg")
        else:
            out = work / "data"
            shutil.rmtree(out, ignore_errors=True)
            command = [sys.executable, "-B", *(part.format(pobg=merged, out=out) for part in DATA_COMMAND)]
            result = subprocess.run(command, cwd=ROOT, text=True, capture_output=True)
            (logs / "data.log").write_text(result.stdout + result.stderr, encoding="utf-8")
            if result.returncode:
                add("data", False, f"用合并后的 POBG 重新生成 data/pobg 失败（exit {result.returncode}），见 logs/data.log")
            else:
                changed = compare_data(ROOT / "data/pobg", out / "data/pobg")
                add("data", True, "生成的表和仓库里的一样" if not changed else
                    f"{len(changed)} 个表变了（{', '.join(changed[:8])}）：PR 里要提交 {out / 'data/pobg'} 的新表")
                results[-1]["changed"] = changed
    if "requirements" not in skip:
        old_lock = git(base, "show", "HEAD:uv.lock", check=False)
        new_lock = (merged / "uv.lock").read_text(encoding="utf-8") if (merged / "uv.lock").is_file() else ""
        changed, added, removed = requirement_changes(pin["requirements"], old_lock, new_lock) if old_lock and new_lock \
            else ({}, [], [])
        detail = "依赖没变" if not (changed or added or removed) else "；".join(filter(None, (
            "版本变化 " + "、".join(f"{n} {a}→{b}" for n, (a, b) in sorted(changed.items())) if changed else "",
            "新依赖 " + "、".join(added) + "（要手工加进 requirements，确认有 Windows x64 / CPython 3.12 的包）" if added else "",
            "去掉的依赖 " + "、".join(removed) if removed else "")))
        add("requirements", not added, detail)
        results[-1].update(changed={n: list(v) for n, v in changed.items()}, added=added, removed=removed)
    return results


# -- merge -------------------------------------------------------------------------------------------
def prepare(work, pin, resume=False):
    """(merged checkout, base checkout); clones fresh unless --resume."""
    merged, base = work / "pobg", work / "pobg-base"
    if resume:
        if not (merged / ".git").is_dir():
            raise SystemExit(f"{merged} 不存在，不能 --resume")
        return merged, base
    for folder in (merged, base):
        shutil.rmtree(folder, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "clone", "-q", "--branch", pin["branch"], pin["repository"], str(merged)], check=True)
    for key, value in (("user.name", "Claude"), ("user.email", "noreply@anthropic.com"), ("core.autocrlf", "false")):
        git(merged, "config", key, value)
    if subprocess.run(["git", "-C", str(merged), "merge-base", "--is-ancestor", pin["commit"], "HEAD"]).returncode:
        raise SystemExit(f"fork 的 {pin['branch']} 不包含固定提交 {pin['commit'][:10]}：先弄清楚分支被谁改了")
    git(merged, "fetch", "-q", pin["upstream"], f"+refs/heads/{pin['upstream_branch']}:refs/remotes/upstream/{pin['upstream_branch']}")
    subprocess.run(["git", "clone", "-q", "--shared", str(merged), str(base)], check=True)
    git(base, "-c", "advice.detachedHead=false", "checkout", "-q", pin["commit"])
    return merged, base


def merge(merged, pin):
    """("merged" | "up-to-date" | "conflict", detail)."""
    upstream = f"upstream/{pin['upstream_branch']}"
    head = git(merged, "rev-parse", upstream)
    if subprocess.run(["git", "-C", str(merged), "merge-base", "--is-ancestor", upstream, "HEAD"]).returncode == 0:
        return "up-to-date", head
    message = (f"Merge POBG upstream {head[:7]} into {pin['branch']}\n\n"
               f"ops/pobg_follow.py merge: {pin['upstream']} {pin['upstream_branch']} at {head}.\n")
    result = subprocess.run(["git", "-C", str(merged), "merge", "--no-ff", "-m", message, upstream],
                            text=True, capture_output=True)
    if result.returncode:
        files = git(merged, "diff", "--name-only", "--diff-filter=U").splitlines()
        return "conflict", files
    return "merged", head


def write_report(work, report):
    (work / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = [f"# 跟进 POBG 上游 {report.get('upstream_head', '')[:10]}", "",
             f"- 结果：{report['result']}", f"- fork：{report.get('fork_branch')}，合并提交 {report.get('merge_commit') or '-'}"]
    if report.get("conflicts"):
        lines += ["- 冲突文件：" + "、".join(report["conflicts"]),
                  f"- 在 {work / 'pobg'} 里解决冲突并 git commit，然后 `ops/pobg_follow.py merge --work {work} --resume`"]
    for item in report.get("checks", []):
        lines.append(f"- {'✓' if item['ok'] else '✗'} {item['name']}：{item['detail']}")
    if report.get("pushed"):
        lines.append(f"- 已推到 fork 新分支 {report['pushed']}")
    (work / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_pin(path, pin, merge_commit, upstream_head, requirement_check):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    data["commit"], data["upstream_base"] = merge_commit, upstream_head
    if requirement_check:
        changed = {n: tuple(v) for n, v in requirement_check.get("changed", {}).items()}
        data["requirements"] = apply_requirements(data["requirements"], changed, requirement_check.get("removed", ()))
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def cmd_merge(args):
    pin = load_pin(args.pin_file)
    work = args.work.resolve()
    merged, base = prepare(work, pin, args.resume)
    report = {"time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "fork_branch": pin["branch"],
              "upstream_head": git(merged, "rev-parse", f"upstream/{pin['upstream_branch']}")}
    if args.resume:
        if git(merged, "diff", "--name-only", "--diff-filter=U"):
            raise SystemExit("还有没解决的冲突")
        state = "merged"
    else:
        state, detail = merge(merged, pin)
        if state == "up-to-date":
            report["result"] = "上游没有新提交，fork 已包含"
            write_report(work, report)
            log(report["result"])
            return 0
        if state == "conflict":
            report.update(result="合并有冲突，停下", conflicts=detail)
            write_report(work, report)
            log(f"冲突：{', '.join(detail)}；报告 {work / 'report.md'}")
            return 2
    report["merge_commit"] = git(merged, "rev-parse", "HEAD")
    report["checks"] = checks(work, merged, base, pin, args.python, skip=set(args.skip or ()))
    ok = all(item["ok"] for item in report["checks"])
    report["result"] = "合并成功，检查都过了" if ok else "合并成功，但有检查没过"
    if ok and args.push:
        branch = f"claude/pobg-follow-{report['upstream_head'][:7]}"
        git(merged, "push", "-q", "origin", f"HEAD:refs/heads/{branch}")
        report["pushed"] = branch
    if ok and args.pin:
        requirement_check = next((c for c in report["checks"] if c["name"] == "requirements"), None)
        write_pin(args.pin_file, pin, report["merge_commit"], report["upstream_head"], requirement_check)
        report["pin"] = str(args.pin_file)
    write_report(work, report)
    log(f"{report['result']}；报告 {work / 'report.md'}")
    return 0 if ok else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["status", "merge"])
    parser.add_argument("--pin-file", type=Path, default=PIN_FILE)
    parser.add_argument("--work", type=Path, help="merge 的工作目录")
    parser.add_argument("--python", default=sys.executable, help="装好 POBG 依赖和 pytest 的 Python")
    parser.add_argument("--resume", action="store_true", help="手工解决冲突并提交后，接着检查")
    parser.add_argument("--push", action="store_true", help="检查都过了就推到 fork 的新分支")
    parser.add_argument("--pin", action="store_true", help="检查都过了就改本仓库的 sources/pobg.json")
    parser.add_argument("--skip", action="append", choices=["pytest", "tools", "package", "data", "requirements"],
                        help="跳过某项检查（演练用）")
    args = parser.parse_args(argv)
    if args.command == "status":
        print(json.dumps(status(load_pin(args.pin_file)), ensure_ascii=False, indent=2))
        return 0
    if not args.work:
        parser.error("merge 需要 --work")
    return cmd_merge(args)


if __name__ == "__main__":
    sys.exit(main())
