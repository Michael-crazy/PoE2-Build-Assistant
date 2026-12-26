#!/usr/bin/env python3
"""Chinese for PoB's keyword popups (src/Data/KeywordPopups.lua, PoB 0.28.0) from PoE2DB's Keywords pages.

  python3 -B ops/poe2db_keyword_popups.py --pob <PoB checkout or engine> [--cache <poe2db-cache>]
      [--out data/terms/pob-localization/keywords.json] [--report report.json]

PoB shows these texts when Alt is held over a passive's tooltip. `/us|cn|tw/Keywords` lists every keyword's
name and explanation, so three cached pages are enough. A popup joins the us entry with the same name whose
text is the same up to spacing and punctuation; only then the Chinese says what PoB's English says. Popups
whose text differs keep their English explanation (the name is still translated when it is unique). Text
with Traditional characters on the cn page is not used.

Output: keywords[PoB id] = {"en": name, "zh_hans"/"zh_hant": name, "text": {language: explanation},
"words": {language: [other wordings of the keyword inside Chinese explanations and passive lines]}}.
The passive lines are PoE2DB's tree files in the cache (tree/data_cn.json, data_tw.json), if there.
Read by src/Modules/AssistantTerms.lua of the PoB branch (keywordPopup, keywordWords).
"""
import argparse
from collections import defaultdict
import html
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import poe2db_fetch  # noqa: E402

FORMAT = "poe2-keyword-popups/1"
LANGS = {"cn": "zh_hans", "tw": "zh_hant"}
ENTRY = re.compile(r'<a href="([^"]+)" class="strong fontinSmallCaps">([^<]*)</a>\s*'
                   r'<div class="fontinRegular">(.*?)</div>', re.S)
SPAN = re.compile(r'<span class="KeywordPopups" data-hover="([^"]*)">([^<]*)</span>')
REF = re.compile(r"\[([^|\]]+)\|?([^\]]*)\]")
HAN = re.compile(r"[\u4e00-\u9fff]")
NUMBER = re.compile(r"\d+(?:\.\d+)?")


def lua_string(text):
    return re.sub(r"\\(\d{1,3}|\r?\n|.)",
                  lambda m: chr(int(m[1])) if m[1].isdigit() else {"n": "\n", "r": "\r", "t": "\t"}.get(m[1], m[1]), text)


def pob_popups(source):
    """{id: (name, description)} of Data/KeywordPopups.lua (read as text, never run)."""
    out = {}
    for block in re.finditer(r'^\t\["([^"]+)"\] = \{\n(.*?)^\t\},', source, re.S | re.M):
        fields = {k: lua_string(v) for k, v in
                  re.findall(r'\["(name|description)"\] = "((?:[^"\\]|\\.|\\\r?\n)*)"', block[2], re.S)}
        out[block[1]] = (fields.get("name", ""), fields.get("description", ""))
    return out


def shown(description):
    """PoB's markup as the player reads it: [Id|word] is "word", [Id] is "Id"."""
    return REF.sub(lambda m: m[2] or m[1], description)


def plain(markup):
    text = re.sub(r"\s*<br\s*/?>\s*", "\n", markup)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    lines = [re.sub(r"[ \t\r]+", " ", line).strip() for line in text.split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def same(text):
    return re.sub(r"[\W_]+", "", text).casefold()


def numbers_agree(english, chinese):
    """Same digits on both sides. "1" is free (Chinese writes "a" and "each" as 1), and an English number word
    may be a digit in the Chinese."""
    a, b = ([n for n in NUMBER.findall(text) if n != "1"] for text in (english, chinese))
    for n in list(b):
        if n in a:
            a.remove(n)
            b.remove(n)
    words = "zero one two three four five six seven eight nine ten".split()
    return not a and all(n.isdigit() and int(n) <= 10 and re.search(rf"\b{words[int(n)]}\b", english, re.I) for n in b)


def page_entries(markup):
    return [{"slug": html.unescape(slug), "name": html.unescape(name).strip(), "text": plain(body), "spans": SPAN.findall(body)}
            for slug, name, body in ENTRY.findall(markup)]


def tree_words(trees):
    """{(lang, keyword id): shown words} of the marks in PoE2DB's passive tree files, [Trap|陷阱]: what the
    passive lines themselves call the keyword. `trees` is {"cn"|"tw": tree data}."""
    out = defaultdict(set)
    for lang, tree in trees.items():
        for node in tree.get("nodes", {}).values():
            for stat in node.get("stats") or []:
                for key, word in REF.findall(stat):
                    out[lang, key].add(word.strip())
    return out


def build(popups, pages, simplified=lambda text: text, trees=None):
    """The table and a report. `pages` is {"us"|"cn"|"tw": markup}."""
    us = page_entries(pages["us"])
    zh = {lang: page_entries(pages[lang]) for lang in LANGS if pages.get(lang)}
    report = {"popups": sum(1 for _, text in popups.values() if text), "joined": 0, "english_differs": [], "not_on_page": [],
              "no_chinese": defaultdict(list), "numbers_differ": defaultdict(list), "traditional_on_cn": []}
    by_name = defaultdict(list)
    for i, entry in enumerate(us):
        by_name[same(entry["name"])].append(i)
    # Entries pair by slug and, within a slug, by order: the pages list the same rows.
    chinese = {}
    for lang, entries in zh.items():
        rows, seen = defaultdict(list), defaultdict(int)
        for entry in entries:
            rows[entry["slug"]].append(entry)
        counts = defaultdict(int)
        for entry in us:
            counts[entry["slug"]] += 1
        for i, entry in enumerate(us):
            slug = entry["slug"]
            if len(rows[slug]) == counts[slug]:
                chinese[lang, i] = rows[slug][seen[slug]]
            seen[slug] += 1
    table, hover_id = {}, {}
    joined = {}
    for key, (name, description) in sorted(popups.items()):
        if not description or not name:
            continue
        found = [i for i in by_name[same(name)] if same(us[i]["text"]) == same(shown(description))]
        entry = {"en": name}
        candidates = found or by_name[same(name)]
        for lang, column in LANGS.items():
            names = {chinese[lang, i]["name"] for i in candidates if (lang, i) in chinese}
            names = {n for n in names if HAN.search(n) and (lang != "cn" or simplified(n) == n)}
            if len(names) == 1:
                entry[column] = names.pop()
        if not by_name[same(name)]:
            report["not_on_page"].append(key)
        elif not found:
            report["english_differs"].append(key)
        texts = {}
        for i in found[:1]:
            joined[key] = i
            refs, spans = REF.findall(description), us[i]["spans"]
            if len(refs) == len(spans):
                for (ref, _), (hover, _) in zip(refs, spans):
                    hover_id.setdefault(hover, ref)
            for lang, column in LANGS.items():
                text = chinese.get((lang, i), {}).get("text", "")
                if not HAN.search(text):
                    report["no_chinese"][column].append(key)
                elif lang == "cn" and simplified(text) != text:
                    report["traditional_on_cn"].append(key)
                elif not numbers_agree(us[i]["text"], text):
                    report["numbers_differ"][column].append(key)
                else:
                    texts[column] = text
        if texts:
            entry["text"] = texts
        if len(entry) > 1:
            table[key] = entry
    # Wordings of a keyword inside other explanations: a link whose hover address the us page also uses.
    words = defaultdict(lambda: defaultdict(set))
    for (lang, i), row in chinese.items():
        for hover, word in row["spans"]:
            key = hover_id.get(hover)
            word = html.unescape(word).strip()
            if key in table and HAN.search(word) and (lang != "cn" or simplified(word) == word):
                words[key][LANGS[lang]].add(word)
    for (lang, key), found in tree_words(trees or {}).items():
        if key in table:
            words[key][LANGS[lang]].update(w for w in found if HAN.search(w) and (lang != "cn" or simplified(w) == w))
    for key, languages in words.items():
        extra = {column: sorted(found - {table[key].get(column)}) for column, found in languages.items()}
        extra = {column: found for column, found in extra.items() if found}
        if extra:
            table[key]["words"] = extra
    report["joined"] = sum(1 for entry in table.values() if entry.get("text"))
    report["with_text"] = {column: sum(1 for e in table.values() if column in e.get("text", {})) for column in LANGS.values()}
    return table, report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pob", type=Path, required=True)
    parser.add_argument("--cache", type=Path, default=poe2db_fetch.DEFAULT_CACHE)
    parser.add_argument("--out", type=Path, default=ROOT / "data/terms/pob-localization/keywords.json")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args(argv)
    import opencc  # generation only: spot Traditional text on the cn page
    fetcher = poe2db_fetch.Fetcher(args.cache, offline=True)
    pages = {lang: fetcher.page(lang, "Keywords") for lang in ("us", *LANGS)}
    popups = pob_popups((args.pob / "src/Data/KeywordPopups.lua").read_text(encoding="utf-8"))
    files = {lang: args.cache / "tree" / f"data_{lang}.json" for lang in LANGS}
    trees = {lang: json.loads(path.read_text(encoding="utf-8")) for lang, path in files.items() if path.is_file()}
    table, report = build(popups, pages, opencc.OpenCC("t2s").convert, trees)
    payload = {"format": FORMAT, "terms_version": "poe2db-1.0", "source": "https://poe2db.tw/{us,cn,tw}/Keywords",
               "script": "ops/poe2db_keyword_popups.py", "keywords": table}
    args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    if args.report:
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v if isinstance(v, (int, dict)) and k == "with_text" or isinstance(v, int) else
                      ({a: len(b) for a, b in v.items()} if isinstance(v, dict) else len(v)) for k, v in report.items()}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
