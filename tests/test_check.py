#!/usr/bin/env python3
"""Tests for scripts/check.py (stdlib fallback backend; no spaCy needed)."""

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHECK = ROOT / "scripts" / "check.py"

_spec = importlib.util.spec_from_file_location("writing_check", CHECK)
check_mod = importlib.util.module_from_spec(_spec)
sys.modules["writing_check"] = check_mod  # dataclasses look the module up here
_spec.loader.exec_module(check_mod)
count_syllables = check_mod.count_syllables


class TestSyllables(unittest.TestCase):
    def test_known_words(self):
        # Values checked against the CMU Pronouncing Dictionary (same
        # expectations as the reference Go program's test data).
        cases = {
            "create": 2, "being": 2, "area": 3, "science": 2,
            "scientist": 3, "temperature": 4, "comfortable": 3,
            "aisle": 1, "wednesday": 2, "the": 1, "cat": 1,
            "well-known": 2,  # hyphenated parts are summed
            "café": 1,        # accented vowels fold to base vowels
        }
        for word, expected in cases.items():
            self.assertEqual(count_syllables(word), expected, word)


class CheckRunner:
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.ignore = self.dir / "ignore.csv"

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, text):
        path = self.dir / name
        path.write_text(text, encoding="utf-8")
        return path

    def run_check(self, *paths, extra=()):
        cmd = [sys.executable, str(CHECK), "--backend", "fallback",
               "--ignore-file", str(self.ignore), *extra,
               *[str(p) for p in paths]]
        return subprocess.run(cmd, capture_output=True, text=True)


class TestReports(CheckRunner, unittest.TestCase):
    PLAIN = (
        "The cat sat on the mat. The dog ran fast across the wet grass to the gate.\n"
        "You should utilize the facilities in order to achieve a number of objectives.\n"
        "The implementation of the methodology utilized in the aforementioned "
        "documentation necessitates further elaboration.\n"
        "Bread was baked by Mary in the kitchen early in the morning before "
        "the children woke up from their dreams.\n"
    )

    def test_three_sections_and_no_dale_chall_score(self):
        path = self.write("in.txt", self.PLAIN)
        r = self.run_check(path)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout
        self.assertIn("HOW TO APPLY THIS REPORT", out)
        self.assertIn("OVERALL STATISTICS", out)
        self.assertIn("SENTENCES TO REVIEW", out)
        # Classic scores computed in Python, matching the Go reference
        # program's output for this exact text.
        self.assertIn("Words: 63", out)
        self.assertIn("Sentences: 5", out)
        self.assertIn("Automated Readability Index: 7.97", out)
        self.assertIn("Flesch-Kincaid Grade: 9.18", out)
        self.assertIn("Flesch Reading Ease: 51.70", out)
        self.assertIn("Classic consensus grade", out)
        self.assertIn("Word familiarity (content words", out)
        # Dale-Chall/Spache word lists are not redistributable: no score line.
        self.assertIn("not reported", out)
        self.assertNotIn("Dale-Chall:", out)
        self.assertNotIn("Spache:", out)

    def test_clean_sentences_omitted_and_replacements_flagged(self):
        path = self.write("in.txt", self.PLAIN)
        out = self.run_check(path).stdout
        # Sentence 1-2 and 5 need no changes; only 3 and 4 are printed.
        self.assertIn("[line 2]", out)
        self.assertIn("[line 3]", out)
        self.assertIn("'utilize' could be 'use'", out)
        self.assertIn("'in order to' could be 'to'", out)
        self.assertNotIn('1. [line 1] "The cat sat', out)
        self.assertNotIn('"Bread was baked by Mary', out)

    def test_plain_text_no_sentences_flagged(self):
        path = self.write(
            "bread.txt",
            "You can make bread at home with flour, water, yeast, and salt. "
            "Mix the flour and salt in a large bowl. Add the water and stir "
            "the mix until it forms a soft dough. Knead the dough for ten "
            "minutes until it feels smooth. Let the bread cool before you slice it.\n",
        )
        r = self.run_check(path)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("No sentences need changes", r.stdout)

    def test_long_sentence_flagged_with_line_number(self):
        long_sentence = (
            "The committee considered the proposal that had been prepared by "
            "the working group during the previous month and decided that the "
            "new rules should apply to all staff from the first of next April "
            "onwards without exception for any department at all.\n"
        )
        path = self.write("long.txt", "Short opening line here.\n" + long_sentence)
        out = self.run_check(path).stdout
        self.assertIn("Long sentence", out)
        self.assertIn("[line 2]", out)

    def test_unknown_hard_word_flagged(self):
        path = self.write(
            "oov.txt",
            "The flurbnaximation sat near the old oak tree by the garden gate today.\n",
        )
        out = self.run_check(path).stdout
        self.assertIn("Hard or uncommon word(s)", out)
        self.assertIn("flurbnaximation", out)

    def test_tier3_word_alone_not_flagged(self):
        # A single less-common (tier 3) long word in an otherwise plain
        # sentence is known English: tier 3 exists to cut false positives.
        vocab = check_mod.Vocab.load(ROOT / "data" / "vocab.tsv")
        word = next(
            w for w, (tier, _pos) in sorted(vocab.entries.items())
            if tier == 3 and count_syllables(w) >= 3 and w.isalpha() and len(w) >= 6
        )
        path = self.write(
            "t3.txt",
            f"The {word} sat near the old oak tree by the garden gate today.\n",
        )
        out = self.run_check(path).stdout
        self.assertIn("No sentences need changes", out)

    def test_ignore_file_suppresses_word_and_replacement(self):
        path = self.write(
            "one.txt",
            "Please utilize the form and return it to the office today.\n",
        )
        first = self.run_check(path)
        self.assertIn("'utilize' could be 'use'", first.stdout)
        r = self.run_check(path, extra=("--add-ignore", "utilize"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("No sentences need changes", r.stdout)
        rows = self.ignore.read_text(encoding="utf-8").splitlines()
        self.assertEqual(rows, ["word", "utilize"])
        again = self.run_check(path)
        self.assertIn("No sentences need changes", again.stdout)

    def test_markdown_code_and_headings_not_flagged(self):
        text = (
            "# Flurbnaximation news today\n\n"
            "A short clear sentence here.\n\n"
            "```python\n"
            "utilize the flurbnaximation in order to achieve a number of objectives here\n"
            "```\n"
        )
        path = self.write("doc.md", text)
        out = self.run_check(path).stdout
        self.assertIn("No sentences need changes", out)

    def test_empty_file_exit_2(self):
        path = self.write("empty.txt", "")
        r = self.run_check(path)
        self.assertEqual(r.returncode, 2)

    def test_multiple_files(self):
        a = self.write("a.txt", "The cat sat on the mat.\n")
        b = self.write("b.txt", "The dog ran fast to the gate.\n")
        r = self.run_check(a, b)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.count("READABILITY CHECK"), 2)


class TestVocabData(unittest.TestCase):
    def test_combined_vocab_format(self):
        lines = (ROOT / "data" / "vocab.tsv").read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0], "lemma\tpos\ttier")
        lemmas = []
        tiers = set()
        for line in lines[1:]:
            lemma, _pos, tier = line.split("\t")
            lemmas.append(lemma)
            tiers.add(tier)
        self.assertEqual(tiers, {"1", "2", "3"})
        self.assertEqual(len(lemmas), len(set(lemmas)))  # tiers are disjoint


if __name__ == "__main__":
    unittest.main()
