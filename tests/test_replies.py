import re
import string
import unittest

from fde.replies import T, render


def fill(template: str) -> str:
    """Fill every placeholder with a short realistic value so the finished sentence can be checked."""
    values = {"timeline": "5-7 working days", "timeline_days": "5-7", "days": "10", "default_days": "10", "sale_days": "3"}
    names = [f for _, f, _, _ in string.Formatter().parse(template) if f]
    return template.format(**{n: values.get(n, "X") for n in names})


class ReplyTemplateTests(unittest.TestCase):
    def test_no_reply_repeats_a_word_or_phrase_next_to_itself(self):
        # Caught a real fault: "5-7 working days working day e" in the Banglish refund reply.
        bad = []
        for code, langs in T.items():
            for lang, template in langs.items():
                raw = fill(template).lower().split()
                words = [w.strip(".,;:!?()\"'।-").rstrip("s") for w in raw]      # "days" and "day" count as the same word
                for size in (1, 2, 3):
                    for i in range(len(words) - 2 * size + 1):
                        window = raw[i:i + 2 * size]
                        crosses_punctuation = any(w[-1] in ".,;:!?)।" for w in window[:-1])
                        if words[i:i + size] == words[i + size:i + 2 * size] and words[i] and not crosses_punctuation \
                                and not words[i].isdigit() and words[i] != "x":
                            bad.append((code, lang, " ".join(words[i:i + 2 * size])))
        self.assertEqual(bad, [])

    def test_every_language_has_the_same_placeholders(self):
        for code, langs in T.items():
            # English prints the whole phrase ("5-7 working days"); the other languages print only the number.
            sets = {lang: {f.replace("timeline_days", "timeline") for _, f, _, _ in string.Formatter().parse(t) if f}
                    for lang, t in langs.items()}
            self.assertEqual(len({frozenset(v) for v in sets.values()}), 1, (code, sets))

    def test_aurora_refund_timeline_reads_correctly_in_each_language(self):
        for lang in ("en", "bn", "banglish"):
            text = render("policy_refund_aurora", lang, timeline="5-7 working days", timeline_days="5-7")
            self.assertIn("5-7", text)
            self.assertEqual(text.count("5-7"), 1)


if __name__ == "__main__":
    unittest.main()
