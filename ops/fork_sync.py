"""Keep the PoB and EE2 forks up with upstream without a force push (U04; .github/workflows/fork-sync.yml).

    FORK_SYNC_TOKEN=... python3 -B ops/fork_sync.py [--dry-run] [--only pob|ee2]

For each fork (pins in sources/pob-branch.json and sources/ee2.json):
  - mirror branch (PoB `dev`, EE2 `master`): moved to upstream's branch head only when that is a
    fast-forward (GitHub ref update with force=false). A fork branch with commits upstream lacks is
    left alone and reported.
  - `poe2-assistant`: when upstream has a release tag newer than what the branch has merged (on top
    of the pinned `base`, not yet an ancestor of the branch), the branch `sync/upstream-<tag>` is
    created at that tag in the fork and a pull request into `poe2-assistant` is opened. Merging it
    with "Create a merge commit" is how upstream is followed (sources/pob-branch.md); nothing here
    merges it or touches `poe2-assistant` itself.
Everything goes through the GitHub REST API (forks share objects with their upstream, so no clone and
no push). Exit status 1 when something needs a person: a diverged branch, a sync branch elsewhere,
or an API error. --dry-run reads only and prints what it would do.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
API = "https://api.github.com"
TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)(?:\.(\d+))?$")
CANDIDATES = 10  # newest tags looked at per run (each costs one compare call)
FORKS = {
    # majors: release tag major versions that are this upstream's PoE2 releases (the PoB-PoE2 repository
    # also carries PoB's PoE1 tags v1.x / v2.x); None = every major
    "pob": {"pin": "pob-branch.json", "branch_key": "name", "mirror": "dev", "upstream_branch": "dev",
            "majors": (0,)},
    "ee2": {"pin": "ee2.json", "branch_key": "branch", "mirror": "master", "upstream_branch": None,
            "majors": None},
}


class Problem(RuntimeError):
    """Something a person has to look at; the run goes on with the next item and exits 1."""


def slug(url):
    found = re.fullmatch(r"https://github\.com/([\w.-]+/[\w.-]+?)(?:\.git)?/?", url)
    if not found:
        raise ValueError(f"not a GitHub repository URL: {url}")
    return found.group(1)


def version(name, majors=None):
    found = TAG.match(name)
    if not found:
        return None
    parts = tuple(int(part or 0) for part in found.groups())
    if majors is not None and parts[0] not in majors:
        return None
    return parts


def release_tags(listing, majors=None):
    """{tag: commit} from `git ls-remote --tags` output; annotated tags count by their peeled commit."""
    tags = {}
    for line in listing.splitlines():
        if "\t" not in line:
            continue
        sha, ref = line.split("\t", 1)
        name = ref[len("refs/tags/"):] if ref.startswith("refs/tags/") else None
        if name is None:
            continue
        peeled = name.endswith("^{}")
        name = name[:-3] if peeled else name
        if version(name, majors) is None:
            continue
        if peeled or name not in tags:
            tags[name] = sha
    return tags


class GitHub:
    def __init__(self, token, api=API):
        self.token, self.api = token, api.rstrip("/")

    def request(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(self.api + path, data=data, method=method, headers={
            "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "poe2-assistant fork-sync",
            **({"Authorization": f"Bearer {self.token}"} if self.token else {}),
            **({"Content-Type": "application/json"} if data else {})})
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                text = response.read().decode()
                return json.loads(text) if text else None
        except urllib.error.HTTPError as error:
            if error.code == 404 and method == "GET":
                return None
            detail = error.read().decode(errors="replace")[:500]
            raise Problem(f"{method} {path}: HTTP {error.code} {detail}") from None

    def branch_sha(self, repo, branch):
        ref = self.request("GET", f"/repos/{repo}/git/ref/heads/{urllib.parse.quote(branch)}")
        return ref["object"]["sha"] if ref else None

    def compare(self, repo, base, head):
        """'identical', 'ahead' (base is an ancestor of head), 'behind' or 'diverged'; with ahead_by."""
        result = self.request("GET", f"/repos/{repo}/compare/{base}...{head}?per_page=1")
        if result is None:
            raise Problem(f"{repo}: cannot compare {base[:10]}...{head[:10]}")
        return result

    def move_branch(self, repo, branch, sha):
        self.request("PATCH", f"/repos/{repo}/git/refs/heads/{urllib.parse.quote(branch)}",
                     {"sha": sha, "force": False})

    def create_branch(self, repo, branch, sha):
        self.request("POST", f"/repos/{repo}/git/refs", {"ref": f"refs/heads/{branch}", "sha": sha})

    def open_pull(self, repo, head, base):
        owner = repo.split("/")[0]
        pulls = self.request("GET", f"/repos/{repo}/pulls?state=open&head={owner}:{urllib.parse.quote(head)}"
                                    f"&base={urllib.parse.quote(base)}")
        return pulls[0] if pulls else None

    def create_pull(self, repo, head, base, title, body):
        return self.request("POST", f"/repos/{repo}/pulls",
                            {"title": title, "head": head, "base": base, "body": body,
                             "maintainer_can_modify": False})


def is_ancestor(gh, repo, older, newer):
    return older == newer or gh.compare(repo, older, newer)["status"] in ("ahead", "identical")


def newest_tag(gh, repo, tags, base, branch_head, majors=None):
    """The newest tag on top of `base` that the branch has not merged; None when it is up to date."""
    ordered = sorted(tags, key=lambda name: version(name, majors), reverse=True)[:CANDIDATES]
    for name in ordered:
        sha = tags[name]
        if is_ancestor(gh, repo, sha, branch_head):
            return None  # merged already; every older tag is too, as far as we follow upstream
        if sha != base and is_ancestor(gh, repo, base, sha):
            return {"tag": name, "sha": sha}
    return None


def pull_body(key, upstream, tag, sha, branch, ahead_by):
    return "\n".join([
        f"上游 {upstream} 发布了 `{tag}`（`{sha[:10]}`），`{branch}` 还没合并它：上游有 {ahead_by} 个新提交。",
        "",
        "这个 PR 由主仓库的定时同步（`ops/fork_sync.py`）自动开出，不会自动合并。",
        "",
        "合并前：",
        f"1. 在主仓库按 `sources/pob-branch.md` 跑合并检查（`ops/rebase_check.py --{key}-onto {sha}` 默认就是合并模式），"
        "有冲突时在工作副本的合并提交里解决。",
        "2. 用 **Create a merge commit** 合并（不要 Squash 或 Rebase：会丢掉上游历史，下次合并又要重来）。",
        f"3. 合并后照常更新主仓库的 pin（`base` = `{sha[:10]}`，`head` = 新分支头）和数据。",
        "",
        "GitHub 在本页显示能否自动合并；有冲突时也可以直接在工作副本解决后推到 "
        f"`{branch}`（普通推送，合并提交是现在分支头的后继）。",
    ])


def sync(gh, key, pin, spec, upstream_tags, dry_run, say):
    fork, upstream = slug(pin["repository"]), slug(pin["upstream"])
    branch = pin[spec["branch_key"]]
    problems = []

    # mirror branch: fast-forward only
    up_branch = spec["upstream_branch"] or pin.get("upstream_branch") or spec["mirror"]
    up_sha, fork_sha = gh.branch_sha(upstream, up_branch), gh.branch_sha(fork, spec["mirror"])
    if not up_sha or not fork_sha:
        problems.append(f"{key}: 找不到 {upstream}:{up_branch} 或 {fork}:{spec['mirror']}")
    elif up_sha == fork_sha:
        say(f"{key}: {fork} {spec['mirror']} 已和上游 {up_branch} 一致（{up_sha[:10]}）")
    else:
        status = gh.compare(fork, fork_sha, up_sha)
        if status["status"] == "ahead":
            say(f"{key}: {fork} {spec['mirror']} {fork_sha[:10]} → {up_sha[:10]}（快进 {status['ahead_by']} 个提交）"
                + ("（演练，未改）" if dry_run else ""))
            if not dry_run:
                gh.move_branch(fork, spec["mirror"], up_sha)
        elif status["status"] == "behind":
            say(f"{key}: {fork} {spec['mirror']} 比上游 {up_branch} 新，不动")
        else:
            problems.append(f"{key}: {fork} {spec['mirror']} 有上游 {up_branch} 没有的提交（{status['status']}），"
                            "没有改动；要跟上需要人来处理")

    # our branch: a PR for the newest upstream release tag it has not merged
    head = gh.branch_sha(fork, branch)
    if not head:
        problems.append(f"{key}: 找不到 {fork}:{branch}")
        return problems
    target = newest_tag(gh, fork, upstream_tags, pin["base"], head, spec["majors"])
    if not target:
        say(f"{key}: {branch} 已合并上游最新的发布 tag")
        return problems
    tag, sha = target["tag"], target["sha"]
    sync_branch = f"sync/upstream-{tag}"
    existing = gh.branch_sha(fork, sync_branch)
    if existing and existing != sha:
        problems.append(f"{key}: {fork}:{sync_branch} 已在 {existing[:10]} 而不是 {tag} 的 {sha[:10]}，没有改动")
        return problems
    pull = gh.open_pull(fork, sync_branch, branch)
    if pull:
        say(f"{key}: {tag} 的合并 PR 已开着：{pull['html_url']}")
        return problems
    ahead_by = gh.compare(fork, head, sha).get("ahead_by", "?")
    if dry_run:
        say(f"{key}: 会建 {fork}:{sync_branch} = {sha[:10]} 并开 PR 合进 {branch}（上游 {ahead_by} 个新提交，演练，未改）")
        return problems
    if not existing:
        gh.create_branch(fork, sync_branch, sha)
    pull = gh.create_pull(fork, sync_branch, branch, f"Merge upstream {tag} into {branch}",
                          pull_body(key, upstream, tag, sha, branch, ahead_by))
    say(f"{key}: 已开 PR 把上游 {tag} 合进 {branch}：{pull['html_url']}")
    return problems


def ls_remote_tags(url):
    return subprocess.run(["git", "ls-remote", "--tags", url], check=True, text=True, capture_output=True).stdout


def load_pin(name, sources=ROOT / "sources"):
    return json.loads((sources / name).read_text(encoding="utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="只读，打印会做什么")
    parser.add_argument("--only", choices=sorted(FORKS))
    args = parser.parse_args()
    token = os.environ.get("FORK_SYNC_TOKEN", "")
    if not token and not args.dry_run:
        raise SystemExit("缺少 FORK_SYNC_TOKEN（只授权两个 fork 的细粒度令牌：Contents、Pull requests、Workflows 读写）")
    gh = GitHub(token)
    lines, problems = [], []

    def say(line):
        print(line, flush=True)
        lines.append(f"- {line}")

    for key, spec in FORKS.items():
        if args.only and key != args.only:
            continue
        pin = load_pin(spec["pin"])
        try:
            tags = release_tags(ls_remote_tags(pin["upstream"]), spec["majors"])
            problems += sync(gh, key, pin, spec, tags, args.dry_run, say)
        except (Problem, subprocess.CalledProcessError) as error:
            problems.append(f"{key}: {error}")
    for problem in problems:
        print(f"::warning::{problem}", flush=True)
        lines.append(f"- ⚠ {problem}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write("## fork 同步\n\n" + "\n".join(lines) + "\n")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
