"""Decide what the release workflow does for this event (R04).

    python -B ops/release_plan.py >> "$GITHUB_OUTPUT"

Reads the GitHub Actions environment (GITHUB_EVENT_NAME, GITHUB_REF, GITHUB_REF_NAME, GITHUB_SHA,
GITHUB_REPOSITORY, input PUBLISH_INPUT) and prints `tag=`, `publish=`, `target=` and `reason=` lines.

  - push of a tag v*: publish that tag (built from the tagged commit), unless its release exists.
  - push to main that changes release/changelog.txt: when the newest VERSION[x.y.z] has no tag yet,
    publish v<x.y.z>; the tag is created on GitHub at the pushed commit by `gh release create`, after
    the build succeeded, so nobody has to push a tag. An existing tag is never moved.
  - workflow_dispatch: build only, unless the input `publish` is true on main (then as a push to main).
Nothing is published twice: an existing release for the tag skips the run.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHANGELOG = ROOT / "release/changelog.txt"
MAIN = "refs/heads/main"


def changelog_version(path=CHANGELOG):
    for line in path.read_text(encoding="utf-8").splitlines():
        found = re.fullmatch(r"VERSION\[(\d+\.\d+\.\d+)\]\[(.+)\]", line.strip())
        if found:
            return found.group(1)
    raise ValueError(f"{path} 没有 VERSION[x.y.z][日期] 行")


def decide(event, ref, sha, version, tags, release_exists, publish_input=False):
    """{tag, publish, target, reason}. `tags`: {name: commit} on the remote; `release_exists(tag)`."""
    if event == "push" and ref.startswith("refs/tags/"):
        tag = ref[len("refs/tags/"):]
        if release_exists(tag):
            return {"tag": tag, "publish": False, "target": "", "reason": f"{tag} 的 Release 已存在，跳过"}
        return {"tag": tag, "publish": True, "target": "", "reason": f"推送了 tag {tag}"}
    tag = f"v{version}"
    wants = (event == "push" and ref == MAIN) or (event == "workflow_dispatch" and publish_input)
    if not wants:
        return {"tag": tag, "publish": False, "target": "", "reason": "只构建，不发布"}
    if ref != MAIN:
        raise SystemExit(f"只能从 main 发布（当前 {ref}）")
    if tag in tags:
        where = "同一提交" if tags[tag] == sha else f"提交 {tags[tag][:10]}"
        return {"tag": tag, "publish": False, "target": "",
                "reason": f"{tag} 已存在（{where}）：changelog 没有新版本，不发布"}
    if release_exists(tag):
        return {"tag": tag, "publish": False, "target": "", "reason": f"{tag} 的 Release 已存在，跳过"}
    return {"tag": tag, "publish": True, "target": sha, "reason": f"changelog 新版本 {version}：在 {sha[:10]} 打 {tag} 并发布"}


def remote_tags(remote="origin"):
    out = subprocess.run(["git", "ls-remote", "--tags", remote], cwd=ROOT, check=True, text=True,
                         capture_output=True).stdout
    tags = {}
    for line in out.splitlines():
        sha, name = line.split("\t")
        name = name[len("refs/tags/"):]
        if name.endswith("^{}"):
            tags[name[:-3]] = sha  # the commit an annotated tag points to
        else:
            tags.setdefault(name, sha)
    return tags


def release_exists(tag, repo):
    return subprocess.run(["gh", "release", "view", tag, "-R", repo], capture_output=True).returncode == 0


def main():
    env = os.environ
    repo = env["GITHUB_REPOSITORY"]
    plan = decide(env["GITHUB_EVENT_NAME"], env["GITHUB_REF"], env["GITHUB_SHA"], changelog_version(),
                  remote_tags(), lambda tag: release_exists(tag, repo),
                  publish_input=env.get("PUBLISH_INPUT", "").lower() == "true")
    for key in ("tag", "target", "reason"):
        print(f"{key}={plan[key]}")
    print(f"publish={'true' if plan['publish'] else 'false'}")
    print(f"[release-plan] {plan['reason']}", file=sys.stderr)


if __name__ == "__main__":
    main()
