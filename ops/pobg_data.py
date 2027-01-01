#!/usr/bin/env python3
"""Generate the MCP (POBG) Simplified Chinese data from the assistant's own 1.0 data and page cache.

  python3 -B ops/pobg_data.py --pobg <POBG checkout> --engine <PoB checkout> [--cache <PoE2DB cache>]
      [--work <dir>] [--offline] [--only passives,items,currency,glossary,gems,index]

One data set for the assistant, its PoB and the MCP server (sources/pobg-data.md):

- POBG's own collectors run in a work copy of the POBG checkout with POBG_ZH=cn and
  POBG_POE2DB_CACHE=<cache>, so every poe2db.tw page comes from the assistant's shared cache
  (scripts/poe2db_fetch.py: pages already there are not fetched again, 4 s between requests).
- What PoE2DB's 1.0 files no longer give is made from the assistant's tables: the passive tree is PoB's
  TreeData/<latest>/tree.lua (the engine the assistant pins), its Simplified names and lines come from
  data/terms/pob-localization/passives.json (ops/pobg_tree.py).
- Names the assistant shows (gems, uniques, bases, currency, classes) replace the collected ones, so the
  MCP answers with the same words as the assistant and its PoB (ops/pobg_names.py, ops/pobg_gems.py).
- The result goes to <POBG checkout>/data/zh_cn (POBG reads it with POBG_ZH=cn) with manifest.json:
  the pinned PoB, the tree version, the assistant's terms version and counts. Campaign and atlas data
  are not collected here yet; their files in data/zh_cn stay as they are.

Nothing is committed or pushed. poe2db_update.py runs this as its `pobg` step.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "ops"))
import poe2db_fetch  # noqa: E402

TERMS = ROOT / "data" / "terms"
PASSIVES = TERMS / "pob-localization" / "passives.json"
STEPS = ["passives", "items", "currency", "glossary", "gems", "names", "index"]
OVERLAY = "zh_cn"
# The data sets this generator writes (data/zh_cn/<set>); everything else in data/zh_cn is kept.
GENERATED = ("passive_tree", "items", "currency", "kg", "catalog", "skill_gems", "spirit_gems", "support_skill_gems")
GEM_INDEX = Path("data/pob/gems.json")
DELAY = "4"


def default_cache():
    return poe2db_fetch.DEFAULT_CACHE


def git(checkout, *args):
    return subprocess.check_output(["git", "-C", str(checkout), *args], text=True).strip()


def make_work(pobg, work):
    """A fresh copy of the POBG checkout's tracked files as they are in the checkout (uncommitted edits
    count: the catalog is how the generator is configured) without data/zh_cn, so the collectors read
    and write data/ and nothing older shadows it. The data/zh_cn sets this generator does not write
    (campaign, atlas) take the place of their data/ copies, so the index built here lists them in
    Simplified, as the MCP reads them."""
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    files = subprocess.check_output(["git", "-C", str(pobg), "ls-files", "-z"]).decode().split("\0")
    for rel in filter(None, files):
        if rel.startswith(f"data/{OVERLAY}/") or not (pobg / rel).is_file():
            continue
        (work / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(pobg / rel, work / rel)
    overlay = pobg / "data" / OVERLAY
    for kept in sorted(p for p in overlay.iterdir() if p.is_dir() and p.name not in GENERATED) if overlay.exists() else []:
        shutil.rmtree(work / "data" / kept.name, ignore_errors=True)
        shutil.copytree(kept, work / "data" / kept.name)
    return work


def check_html_parser(python=sys.executable):
    """Stop when this Python's Beautiful Soup puts what follows a <br/> inside it on a page that also
    has <br> (4.12.3, Ubuntu 24.04's package, does): the collectors replace the <br>, so the second line of two-line modifiers would go missing."""
    probe = ("from bs4 import BeautifulSoup as B; "
             "print([len(br.contents) for br in B('<p>a<br>b<br/>c</p>', 'html.parser').find_all('br')])")
    result = subprocess.run([python, "-c", probe], capture_output=True, text=True)
    if result.stdout.strip() != "[0, 0]":
        raise SystemExit("this Python has no Beautiful Soup that reads PoE2DB's line breaks; run with POBG's "
                         "locked packages (uv sync in the POBG checkout, then its .venv/bin/python)")


def env_for(cache, offline=False):
    env = dict(os.environ, POBG_ZH="cn", POBG_POE2DB_CACHE=str(cache), POBG_POLITE_DELAY=DELAY,
               PYTHONDONTWRITEBYTECODE="1")
    if offline:
        env["POE2DB_OFFLINE"] = "1"
    env["POBG_HOVER_OFFLINE"] = "1"   # keyword slugs come from POBG's own data: pobg_names.keywords
    return env


def module(work, env, name, *args):
    """python -m <name> inside the work copy (POBG's collectors resolve data/ and output/ from there)."""
    command = [sys.executable, "-B", "-m", name, *map(str, args)]
    print("$", " ".join(command[3:]), flush=True)
    subprocess.run(command, check=True, cwd=work, env=env)


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def write_jsonl(path, records):
    text = "".join(json.dumps(r, ensure_ascii=False, sort_keys=False) + "\n" for r in records)
    Path(path).write_text(text, encoding="utf-8")


def copy_out(work, pobg):
    """work/data/<set> -> <pobg>/data/zh_cn/<set> for the generated sets (whole folders, so a file the
    collectors no longer write does not linger)."""
    target = pobg / "data" / OVERLAY
    copied = []
    for name in GENERATED:
        source = work / "data" / name
        if not source.exists():
            continue
        dest = target / name
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(source, dest)
        copied.append(name)
    # PoB's gem index has one place for every language (src/pob_gems.py): what export_pob can put in a build.
    index = work / GEM_INDEX
    if index.exists():
        (pobg / GEM_INDEX).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(index, pobg / GEM_INDEX)
        copied.append("pob")
    return copied


def counts(data):
    out = {}
    for path in sorted(Path(data).rglob("*.jsonl")):
        out[path.relative_to(data).as_posix()] = sum(1 for line in path.open(encoding="utf-8") if line.strip())
    return out


def write_manifest(pobg, engine, tree_version, built_at):
    passives = json.loads(PASSIVES.read_text(encoding="utf-8"))
    pin = json.loads((ROOT / "sources/pob-branch.json").read_text(encoding="utf-8"))
    data = pobg / "data" / OVERLAY
    manifest = {
        "format": 1,
        "built_at": built_at,
        "generator": "PoE2-Build-Assistant ops/pobg_data.py",
        "assistant_commit": git(ROOT, "rev-parse", "HEAD"),
        "pob_commit": pin["head"],
        "engine_commit": git(engine, "rev-parse", "HEAD") if (Path(engine) / ".git").exists() else None,
        "tree_version": tree_version,
        "terms_version": passives.get("terms_version"),
        "pob_tree_version": passives.get("pob_tree_version"),
        "sets": list(GENERATED),
        "counts": counts(data),
    }
    (data / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pobg", type=Path, required=True, help="POBG checkout; data/zh_cn is rewritten")
    parser.add_argument("--engine", type=Path, required=True, help="the assistant's PoB checkout (src/TreeData)")
    parser.add_argument("--cache", type=Path, default=default_cache())
    parser.add_argument("--work", type=Path, default=Path.home() / ".cache/poe2-assistant/pobg-work")
    parser.add_argument("--offline", action="store_true", help="read the page cache only")
    parser.add_argument("--only", help="comma-separated steps: " + ",".join(STEPS))
    parser.add_argument("--keep-work", action="store_true", help="reuse the work copy (after --only runs)")
    args = parser.parse_args(argv)
    steps = args.only.split(",") if args.only else STEPS
    unknown = set(steps) - set(STEPS)
    if unknown:
        parser.error(f"unknown steps: {sorted(unknown)}")

    check_html_parser()
    import pobg_tree, pobg_gems, pobg_names  # noqa: E401  (the parts, imported late so --help is cheap)

    pobg, engine, cache = args.pobg.resolve(), args.engine.resolve(), args.cache.expanduser().resolve()
    work = args.work.expanduser().resolve()
    if not (args.keep_work and work.exists()):
        make_work(pobg, work)
    env = env_for(cache, args.offline)
    offline = ["--offline"] if args.offline else []
    fetcher = poe2db_fetch.Fetcher(cache, offline=args.offline or None)
    built_at = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    tree_version = pobg_tree.tree_version(engine)

    if "passives" in steps:
        pobg_tree.prepare(work, engine, fetcher, PASSIVES)
        module(work, env, "src.scrapers.collect_passives", *offline)
    if "items" in steps:
        module(work, env, "src.scrapers.collect_items", *offline)
    if "currency" in steps:
        module(work, env, "src.scrapers.collect_currency", *offline)
    if "glossary" in steps:
        pobg_names.glossary(work, env, module)
    if "gems" in steps:
        pobg_gems.collect(work, env, module, offline=args.offline)
    if "names" in steps:
        print(json.dumps(pobg_names.apply(work, TERMS), ensure_ascii=False), flush=True)
        print(json.dumps(pobg_gems.apply(work, TERMS), ensure_ascii=False), flush=True)
        print(json.dumps({"keywords": pobg_names.keywords(work, pobg)}, ensure_ascii=False), flush=True)
    if "index" in steps:
        module(work, env, "src.pob_gems", "build", ROOT / "sources/pob-gems.json",
               "--pob-version", json.loads((ROOT / "sources/pob-branch.json").read_text())["head"][:8],
               "--out", work / GEM_INDEX)
        module(work, env, "src.catalog.entity_index", "build")
        print(json.dumps(pobg_names.index(work, TERMS), ensure_ascii=False), flush=True)
        module(work, env, "src.kg.stats")
        copied = copy_out(work, pobg)
        manifest = write_manifest(pobg, engine, tree_version, built_at)
        print(json.dumps({"copied": copied, "counts": manifest["counts"]}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
