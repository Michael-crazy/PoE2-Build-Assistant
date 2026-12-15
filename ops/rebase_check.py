"""Bring our PoB and EE2 branches up to an upstream commit and run the regression checks (U04).

Upstream is merged into our branch (a merge commit on top of the branch head, `--mode merge`, the
default), so the result is a fast-forward of the published branch and a normal push publishes it;
history is never rewritten. `--mode rebase` is the old way (rebase from the pinned base, needs a
force push). Works in a scratch directory on Linux; the home repositories and branches are never
changed. Conflicts are reported (the merge or rebase is aborted), not resolved, except that a
conflict only in EE2's renderer/package-lock.json is resolved by taking upstream's lock file and
regenerating it.

  python3 -B ops/rebase_check.py --work /tmp/u04-check [--fetch] [--mode merge|rebase]
      [--pob-onto upstream/dev] [--ee2-onto upstream/master] [--skip-pob] [--skip-ee2]
      [--no-replay]   skip the legacy install-script replay (see below)
      [--pob-suite]   also run the full scripts/ suite against the rebased PoB
      [--pob-branch task/X]  check a task branch of the PoB home repo instead of the pinned one
      [--ee2-branch task/X]  same for the EE2 home repo
      [--sources DIR]  read pob-branch.json / ee2.json from DIR instead of sources/ (U05 watcher, drills)

Pins and repositories come from sources/pob-branch.json and sources/ee2.json; see
sources/pob-branch.md. Exit status 0 only when every merge/rebase and check passes.

The replay check compares the legacy install scripts applied to the new upstream with our first
commits (up to U01) on that upstream. In merge mode those commits are cherry-picked onto the new
upstream in a scratch work tree for the comparison; if that conflicts the check fails and names the
files (after a deliberate change there, e.g. new upstream DLLs, use --no-replay and say why).
"""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ops"))
import pob_branch  # noqa: E402

STATE = Path.home() / ".local/state/poe2-assistant"
RUNTIME = STATE / "p02-runtime"
I18N = STATE / "i18n"
IDENTITY = {"GIT_AUTHOR_NAME": "Claude", "GIT_AUTHOR_EMAIL": "noreply@anthropic.com",
            "GIT_COMMITTER_NAME": "Claude", "GIT_COMMITTER_EMAIL": "noreply@anthropic.com"}
LOCKFILE = "renderer/package-lock.json"


def run(cmd, cwd=None, env=None, check=True):
    result = subprocess.run(cmd, cwd=cwd, env={**os.environ, **IDENTITY, **(env or {})},
                            text=True, capture_output=True)
    if check and result.returncode:
        raise RuntimeError(f"{' '.join(map(str, cmd))} failed:\n{result.stdout}{result.stderr}")
    return result


def git(repo, *args, check=True):
    return run(["git", "-C", str(repo), *args], check=check)


SOURCES = ROOT / "sources"


def load(name):
    return json.loads((SOURCES / name).read_text(encoding="utf-8"))


def clone(home, work, upstream_refs):
    if work.exists():
        shutil.rmtree(work)
    git(home.parent, "clone", "-q", "--no-checkout", str(home), str(work))
    git(work, "fetch", "-q", str(home), upstream_refs)


def rebase(repo, base, onto, branch, resolve_lockfile=False):
    """Rebase `branch` from `base` onto `onto`; return a report dict."""
    report = {"onto": git(repo, "rev-parse", onto).stdout.strip(), "base": base,
              "upstream_commits": int(git(repo, "rev-list", "--count", f"{base}..{onto}").stdout),
              "our_commits": int(git(repo, "rev-list", "--count", f"{base}..{branch}").stdout),
              "conflicts": [], "auto_resolved": [], "mode": "rebase"}
    git(repo, "checkout", "-q", "-B", "rebase-check", branch)
    result = git(repo, "rebase", "-q", "--onto", onto, base, check=False)
    while result.returncode:
        files = git(repo, "diff", "--name-only", "--diff-filter=U").stdout.split()
        subject = git(repo, "log", "-1", "--format=%h %s", "REBASE_HEAD", check=False).stdout.strip()
        if resolve_lockfile and files == [LOCKFILE]:
            git(repo, "checkout", "--ours", "--", LOCKFILE)  # upstream's lock file
            run(["npm", "install", "--package-lock-only", "--ignore-scripts", "--no-audit", "--no-fund"],
                cwd=repo / "renderer")
            git(repo, "add", LOCKFILE)
            report["auto_resolved"].append({"commit": subject, "files": files})
            result = git(repo, "-c", "core.editor=true", "rebase", "--continue", check=False)
            continue
        report["conflicts"].append({"commit": subject, "files": files})
        git(repo, "rebase", "--abort")
        break
    report["head"] = git(repo, "rev-parse", "HEAD").stdout.strip() if not report["conflicts"] else None
    return report


def merge(repo, base, onto, branch, resolve_lockfile=False):
    """Merge `onto` into `branch` (a merge commit, never a rewrite); return the same report as rebase()."""
    report = {"onto": git(repo, "rev-parse", onto).stdout.strip(), "base": base, "mode": "merge",
              "upstream_commits": int(git(repo, "rev-list", "--count", f"{branch}..{onto}").stdout),
              "our_commits": int(git(repo, "rev-list", "--count", f"{onto}..{branch}").stdout),
              "conflicts": [], "auto_resolved": []}
    git(repo, "checkout", "-q", "-B", "rebase-check", branch)
    if report["upstream_commits"] == 0:  # already merged (or the same commit): nothing to do
        report["head"] = git(repo, "rev-parse", "HEAD").stdout.strip()
        return report
    name = onto.replace("refs/remotes/", "").replace("refs/tags/", "")
    message = f"Merge upstream {name} ({report['onto'][:10]})"
    result = git(repo, "merge", "-q", "--no-ff", "--no-edit", "-m", message, report["onto"], check=False)
    if result.returncode:
        files = git(repo, "diff", "--name-only", "--diff-filter=U").stdout.split()
        if resolve_lockfile and files == [LOCKFILE]:
            git(repo, "checkout", "--theirs", "--", LOCKFILE)  # upstream's lock file
            run(["npm", "install", "--package-lock-only", "--ignore-scripts", "--no-audit", "--no-fund"],
                cwd=repo / "renderer")
            git(repo, "add", LOCKFILE)
            git(repo, "commit", "-q", "--no-edit")
            report["auto_resolved"].append({"commit": message, "files": files})
        else:
            report["conflicts"].append({"commit": message, "files": files or ["(merge failed)"],
                                        "detail": (result.stdout + result.stderr)[-500:]})
            git(repo, "merge", "--abort", check=False)
    report["head"] = git(repo, "rev-parse", "HEAD").stdout.strip() if not report["conflicts"] else None
    return report


def check(name, func, results):
    try:
        detail = func()
        results.append({"check": name, "ok": True, "detail": detail})
    except Exception as error:  # report every failing check, keep going
        results.append({"check": name, "ok": False, "detail": str(error)[-3000:]})


def our_first_commits(repo, count):
    """Our oldest `count` commits (merges left out), oldest first; upstream commits are excluded."""
    ours = git(repo, "rev-list", "--reverse", "--topo-order", "--no-merges", "upstream-onto..HEAD").stdout.split()
    if len(ours) < count:
        raise AssertionError(f"only {len(ours)} commits of ours on top of upstream, expected at least {count}")
    return ours[:count]


def migrated_on_onto(repo, work, mode):
    """The U01 commit (last of the `migrate` commits) as it sits on the new upstream: in rebase mode the
    rebased commit itself; in merge mode the migrate commits cherry-picked onto upstream-onto."""
    first = our_first_commits(repo, pob_branch.MIGRATED)
    if mode == "rebase":
        return first[-1]
    tree = work / "replay-worktree"
    git(repo, "worktree", "remove", "--force", str(tree), check=False)
    if tree.exists():
        shutil.rmtree(tree)
    git(repo, "worktree", "add", "-q", "--detach", str(tree), "upstream-onto")
    try:
        for commit in first:
            result = git(tree, "cherry-pick", "--allow-empty", "--keep-redundant-commits", commit, check=False)
            if result.returncode:
                files = git(tree, "diff", "--name-only", "--diff-filter=U").stdout.split()
                git(tree, "cherry-pick", "--abort", check=False)
                subject = git(repo, "log", "-1", "--format=%h %s", commit).stdout.strip()
                raise AssertionError(f"{subject} does not apply to the new upstream ({', '.join(files)}); "
                                     "check the conflict, then rerun with --no-replay and say why")
        return git(tree, "rev-parse", "HEAD").stdout.strip()
    finally:
        git(repo, "worktree", "remove", "--force", str(tree), check=False)


def pob_checks(repo, work, suite, mode="merge", replay_scripts=True):
    tree = work / "pob-tree"
    if tree.exists():
        shutil.rmtree(tree)
    tree.mkdir(parents=True)
    archive = subprocess.run(["git", "-C", str(repo), "archive", "HEAD"], check=True, capture_output=True)
    subprocess.run(["tar", "-x", "-C", str(tree)], input=archive.stdout, check=True)
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    (tree / ".pob-commit").write_text(head + "\n", encoding="utf-8")
    engine_env = {"POB_ENGINE": str(tree), "POE2_POB_CANDIDATE": head}
    release, source = I18N / "PathOfBuilding-PoE2-i18n-portable.zip", I18N / "source"
    results = []

    def replay():
        # The legacy scripts applied to the new upstream must still give exactly the
        # commit that `migrate` made from them (the U01 commit), placed on that upstream.
        if not replay_scripts:
            return "skipped (--no-replay)"
        migrated = migrated_on_onto(repo, work, mode)
        subject = git(repo, "log", "-1", "--format=%s", migrated).stdout.strip()
        if not subject.startswith("U01:"):
            raise AssertionError(f"commit {pob_branch.MIGRATED} is not the U01 hook: {subject}")
        trees = {}
        for name, ref in (("pob-onto", "upstream-onto"), ("pob-migrated", migrated)):
            trees[name] = work / name
            if trees[name].exists():
                shutil.rmtree(trees[name])
            trees[name].mkdir()
            data = subprocess.run(["git", "-C", str(repo), "archive", ref], check=True, capture_output=True)
            subprocess.run(["tar", "-x", "-C", str(trees[name])], input=data.stdout, check=True)
        scripted = pob_branch.scripted(trees["pob-onto"], work / "pob-scripted", release, source)
        report = pob_branch.compare(scripted, trees["pob-migrated"],
                                    pob_branch.SCRIPT_ONLY | {pob_branch.PROVENANCE})
        if report["only_left"] or report["only_right"] or report["different"]:
            raise AssertionError(f"scripts on upstream differ from our commits on upstream: {report}")
        return f"scripts on upstream == our {subject[:4]} commit on upstream ({report['same']} files)"

    def runtime():
        problems = pob_branch.verify_runtime(tree, release)
        if problems:
            raise AssertionError("; ".join(problems))
        return "i18n runtime matches the pinned release"

    def paste():
        prelude = f'package.cpath="{RUNTIME}/?.so;"..package.cpath; utf8=require("lua-utf8")'
        return run([str(RUNTIME / "LuaJIT/src/luajit"), "-e", prelude,
                    str(ROOT / "ops/check_pob_unicode_paste.lua"),
                    str(tree / "src/Classes/EditControl.lua")]).stdout.strip()

    def lua_syntax():
        changed = git(repo, "diff", "--name-only", "--diff-filter=AM", "upstream-onto", "HEAD",
                      "--", "*.lua").stdout.split()
        for name in changed:
            run([str(RUNTIME / "LuaJIT/src/luajit"), "-e", f'assert(loadfile("{tree / name}"))'])
        return f"{len(changed)} changed Lua files compile"

    def hook():
        return run([sys.executable, "-B", "-m", "unittest", "-q", "test_hook_pob_assistant"],
                   cwd=ROOT / "ops").stderr.strip().splitlines()[-1]

    def engine():
        return run([sys.executable, "-B", "-m", "unittest", "-q", "test_pob_server"],
                   cwd=ROOT / "scripts", env=engine_env).stderr.strip().splitlines()[-1]

    def terms():
        # P03: Chinese display lines keep PoB's numbers (whole tree and unique database).
        if not (tree / "src/Modules/AssistantTerms.lua").exists():
            return "no AssistantTerms.lua (before P03)"
        out = run([sys.executable, "-B", str(ROOT / "ops/check_pob_terms.py"), "--pob", str(tree)])
        return " ".join(out.stdout.strip().splitlines()[-3:])

    def full_suite():
        result = run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "scripts", "-p", "test_*.py"],
                     cwd=ROOT, env=engine_env, check=False)
        out = result.stderr.strip().splitlines()
        if result.returncode:  # name the failing tests (the report keeps the last 3000 characters)
            failing = [line for line in out if line.startswith(("ERROR: ", "FAIL: "))]
            raise AssertionError("\n".join(failing[:40] + out[-3:]))
        return " ".join(out[-3:])

    for name, func in [("replay install scripts", replay), ("i18n runtime", runtime),
                       ("Lua syntax", lua_syntax), ("P07 paste", paste), ("U01 hook", hook),
                       ("real engine (test_pob_server)", engine), ("P03 terms numbers", terms)]:
        check(name, func, results)
    if suite:
        check("full scripts suite", full_suite, results)
    return results


def ee2_checks(repo):
    results = []
    for package in ("main", "renderer"):
        check(f"{package}: npm ci", lambda p=package: run(
            ["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund"], cwd=repo / p).stdout[-200:], results)
    commands = {
        "main": [["npx", "tsc", "--noEmit"], ["npx", "eslint", "src"], ["npx", "prettier", "--check", "src"]],
        "renderer": [["npx", "vue-tsc", "--noEmit"], ["npx", "eslint", "--ext", ".ts,.vue", "src"],
                     ["npx", "prettier", "--check", "src"]],
    }
    for package, cmds in commands.items():
        for cmd in cmds:
            check(f"{package}: {' '.join(cmd[1:])}", lambda c=cmd, p=package: (
                run(c, cwd=repo / p).stdout.strip().splitlines() or ["ok"])[-1], results)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--work", type=Path, required=True, help="scratch directory (replaced)")
    parser.add_argument("--fetch", action="store_true", help="fetch upstream into the home repos first")
    parser.add_argument("--pob-onto", default="upstream/dev")
    parser.add_argument("--ee2-onto", default="upstream/master")
    parser.add_argument("--skip-pob", action="store_true")
    parser.add_argument("--skip-ee2", action="store_true")
    parser.add_argument("--pob-suite", action="store_true", help="run the full scripts/ suite too")
    parser.add_argument("--pob-branch", help="PoB branch to check (default: pob-branch.json name)")
    parser.add_argument("--ee2-branch", help="EE2 branch to check (default: ee2.json branch)")
    parser.add_argument("--sources", type=Path, help="folder with the pins (default: sources/)")
    parser.add_argument("--mode", choices=("merge", "rebase"), default="merge",
                        help="merge upstream into our branch (default, no force push) or rebase (old way)")
    parser.add_argument("--no-replay", action="store_true", help="skip the legacy install-script replay check")
    args = parser.parse_args()
    if args.sources:
        global SOURCES
        SOURCES = args.sources.resolve()
    args.work.mkdir(parents=True, exist_ok=True)
    report = {}

    if not args.skip_pob:
        pin = load("pob-branch.json")
        home = Path(os.path.expanduser(pin["home"]))
        if args.fetch:
            git(home, "fetch", "-q", "upstream")
        repo = args.work / "pob"
        clone(home, repo, "+refs/remotes/upstream/*:refs/remotes/upstream/*")
        follow = merge if args.mode == "merge" else rebase
        result = follow(repo, pin["base"], args.pob_onto.replace("upstream/", "refs/remotes/upstream/"),
                        f"origin/{args.pob_branch or pin['name']}")
        if not result["conflicts"]:
            git(repo, "update-ref", "refs/heads/upstream-onto", result["onto"])
            result["checks"] = pob_checks(repo, args.work, args.pob_suite, args.mode, not args.no_replay)
        report["pob"] = result

    if not args.skip_ee2:
        pin = load("ee2.json")
        home = Path(os.path.expanduser(pin["home"]))
        repo = args.work / "ee2"
        clone(home, repo, "+refs/heads/*:refs/remotes/origin/*")
        git(repo, "remote", "add", "upstream", pin["upstream"])
        git(repo, "fetch", "-q", "--tags", "upstream")
        follow = merge if args.mode == "merge" else rebase
        result = follow(repo, pin["base"], args.ee2_onto, f"origin/{args.ee2_branch or pin['branch']}",
                        resolve_lockfile=True)
        if not result["conflicts"]:
            result["checks"] = ee2_checks(repo)
        report["ee2"] = result

    (args.work / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    ok = True
    for name, result in report.items():
        print(f"== {name}: {result.get('mode', 'rebase')} {result['onto'][:10]} (+{result['upstream_commits']} upstream, "
              f"{result['our_commits']} ours)")
        for item in result["auto_resolved"]:
            print(f"   auto-resolved {item['files']} in {item['commit']}")
        for item in result["conflicts"]:
            ok = False
            print(f"   CONFLICT in {item['commit']}: {', '.join(item['files'])}")
        for item in result.get("checks", []):
            ok &= item["ok"]
            print(f"   {'ok  ' if item['ok'] else 'FAIL'} {item['check']}: {item['detail'].splitlines()[-1] if item['detail'] else ''}")
    print(f"report: {args.work / 'report.json'}")
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
