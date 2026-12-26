import unittest

import poe2db_keyword_popups as kp

POPUPS = '''return {
\t["Blind"] = {
\t\t["description"] = "Being Blinded causes 20% less [Accuracy] Rating for 4 seconds.\\13\\
\\13\\
Say \\"no\\" to [Evasion|Evading].",
\t\t["name"] = "Blind",
\t},
\t["Empty"] = {
\t\t["description"] = "",
\t\t["name"] = "",
\t},
\t["Accuracy"] = {
\t\t["description"] = "Used to hit.",
\t\t["name"] = "Accuracy",
\t},
\t["Evasion"] = {
\t\t["description"] = "Up to two dodges.",
\t\t["name"] = "Evasion",
\t},
}
'''


def page(*rows):
    return "".join(f'<a href="{slug}" class="strong fontinSmallCaps">{name}</a><div class="fontinRegular">{text}</div></div>'
                   for slug, name, text in rows)


def link(token, word):
    return f'<span class="KeywordPopups" data-hover="{token}">{word}</span>'


US = page(("Blind", "Blind", f"Being Blinded causes 20% less {link('?s=a', 'Accuracy')} Rating for 4 seconds.<br /> <br />"
           f"Say &quot;no&quot; to {link('?s=e', 'Evading')}."),
          ("Accuracy", "Accuracy", "Used to hit."), ("Evasion", "Evasion", "Up to two dodges."))


def cn(blind_seconds=4, accuracy="用于击中。"):
    return page(("Blind", "致盲", f"致盲使{link('?s=a', '命中')}值总降 20%，持续 {blind_seconds} 秒。<br />对{link('?s=e', '闪避值')}说不。"),
                ("Accuracy", "命中", accuracy), ("Evasion", "闪避", "最多 2 次。"))


class KeywordPopupTests(unittest.TestCase):
    def setUp(self):
        self.popups = kp.pob_popups(POPUPS)

    def test_reads_pob_table(self):
        self.assertEqual(self.popups["Empty"], ("", ""))
        self.assertEqual(kp.shown(self.popups["Blind"][1]),
                         'Being Blinded causes 20% less Accuracy Rating for 4 seconds.\r\n\r\nSay "no" to Evading.')

    def test_joins_same_english(self):
        table, report = kp.build(self.popups, {"us": US, "cn": cn()})
        self.assertEqual(table["Blind"]["text"], {"zh_hans": "致盲使命中值总降 20%，持续 4 秒。\n对闪避值说不。"})
        self.assertEqual(table["Evasion"]["words"], {"zh_hans": ["闪避值"]})
        self.assertNotIn("words", table["Accuracy"])
        self.assertEqual(report["with_text"]["zh_hans"], 3)

    def test_other_english_keeps_the_name_only(self):
        popups = dict(self.popups, Accuracy=("Accuracy", "Something else."))
        table, report = kp.build(popups, {"us": US, "cn": cn()})
        self.assertEqual(table["Accuracy"], {"en": "Accuracy", "zh_hans": "命中"})
        self.assertEqual(report["english_differs"], ["Accuracy"])

    def test_wrong_number_and_traditional_text_are_dropped(self):
        table, report = kp.build(self.popups, {"us": US, "cn": cn(8, "用於擊中。")}, lambda t: t.replace("於擊", "于击"))
        self.assertNotIn("text", table["Blind"])
        self.assertEqual(report["numbers_differ"]["zh_hans"], ["Blind"])
        self.assertNotIn("text", table["Accuracy"])
        self.assertEqual(report["traditional_on_cn"], ["Accuracy"])

    def test_words_of_the_passive_lines(self):
        trees = {"cn": {"nodes": {"1": {"stats": ["[Blind|致盲]效果", "[Accuracy]"]}}}, "tw": {"nodes": {}}}
        words = kp.tree_words(trees)
        self.assertEqual(words["cn", "Blind"], {"致盲"})
        self.assertEqual(words["cn", "Accuracy"], {""})


if __name__ == "__main__":
    unittest.main()
