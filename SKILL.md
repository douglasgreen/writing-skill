---
name: readability-check
description: Check the readability of English prose or Markdown files and revise flagged sentences. Use when the user asks to check readability, simplify or plain-language a document, hit a target reading grade, or review writing for hard sentences and uncommon words. Runs scripts/check.py, which reports overall grade scores plus per-sentence suggestions (length, rare or long words, replaceable jargon, passive voice) for the agent to apply selectively.
---

# Readability check

Run the checker on a file, then apply its suggestions selectively —
they are advice, not rules. Preserve the author's meaning and any
precise terminology; only change a sentence if the change genuinely
makes it easier to read.

## How to run

From this skill's directory (the directory containing this
`SKILL.md`):

```sh
python3 scripts/check.py path/to/file.md
```

Options you may need:

- `--target-grade N` — target consensus grade (default 10). Use
  about 8 for general-public text, 10 for technical material aimed
  at general readers, 12+ only for specialist audiences.
- `--add-ignore WORD` (repeatable) — add a word or phrase to the
  ignore list before checking (see below).
- `--backend fallback` — force the stdlib backend. By default the
  checker uses spaCy (`en_core_web_sm`) when it is installed, which
  enables POS-aware word checks, passive voice, and procedural
  (imperative) sentence detection. Without spaCy it still works,
  slightly less precisely.

No other files are needed: the vocabulary and replacement data in
`data/` are resolved relative to the script.

## How to apply the output

The report has three sections:

1. **How to apply this report** — the ground rules (also restated
   here): suggestions are voluntary; do not chase the score by
   chopping sentences into fragments or deleting precise terms.
2. **Overall statistics** — word/sentence counts, the classic
   grade formulas (Automated Readability Index, Coleman-Liau,
   Flesch-Kincaid, Gunning Fog, SMOG, plus Flesch Reading Ease,
   Linsear Write and FORCAST), their mean as the *classic consensus
   grade*, and word-familiarity coverage from the tiered vocabulary
   (tier 1 core, tier 2, tier 3 less common, not listed). There is
   deliberately no Dale-Chall or Spache score: those word lists are
   not redistributable, so tier coverage is the substitute signal.
   Short-sample notes (e.g. SMOG is normed on 30 sentences) may
   appear; they do not block editing.
3. **Sentences to review** — only sentences with issues, each with
   bulleted suggestions underneath: long or dense sentences, hard
   or uncommon words (plausible simpler alternatives from the
   replacement list are shown), jargon that could be replaced
   (`utilize` → `use`), and passive voice. Sentences not listed
   need no change.

For each listed sentence, decide in context:

- **Split or tighten** genuinely long sentences (over ~30 words,
  or 25+ when dense); keep the original meaning and order where
  possible.
- **Replace** a flagged word only when the simpler word says the
  same thing in this sentence. Keep technical terms that carry the
  meaning (ingredient names, product names, standard terms).
- **Ignore passive voice** when the actor is unknown, irrelevant,
  or conventional for the genre.
- If a suggestion would not improve the sentence, leave it alone.

## The ignore list (`~/.writing-ignore.csv`)

Words and phrases that are correct in context (names, technical
terms, deliberate choices) can be recorded so later checks do not
report them again:

```sh
python3 scripts/check.py --add-ignore serendipity --add-ignore "spin doctor" path/to/file.md
```

This maintains `~/.writing-ignore.csv` (header `word`, one entry
per line) in the user's home directory. Add an entry whenever you
(after reading the sentence) judge a flagged word or replacement
phrase to be correct here — use the base form (lemma) where the
flagged form is inflected, e.g. add `utilize` for "utilized".
Entries are matched case-insensitively against word lemmas and
phrases, and also suppress that phrase's replacement suggestion.

## Workflow

1. Run the checker on the target file.
2. Edit the flagged sentences in the file, applying only the
   suggestions that improve the writing; add correct-in-context
   words to the ignore list as you go.
3. Re-run the checker. Repeat until every remaining suggestion is
   one you have consciously decided to keep (or the consensus grade
   is at/below target and no flagged sentence can be improved
   without losing meaning).
4. Summarise for the user: final consensus grade, target, how many
   sentences were changed, and any words added to the ignore list.

## Limits to keep in mind

- The checker analyses prose only: Markdown code fences, tables,
  frontmatter, and HTML comments are excluded, and headings/list
  items are treated as separate blocks. Scores on such files are
  therefore not directly comparable with whole-file counters.
- Grade formulas are proxies (sentence length, syllables/word,
  character counts). A text can score well and still be unclear,
  or score high because its subject needs precise terms. Judge
  the writing, not just the number — which is why this skill is
  meant for an agent that reads the sentences.
- Tier 3 words are known but less common English. A single tier 3
  word does not flag a sentence by itself; the checker lists such
  words when they cluster with other hard words or in an already
  long/dense sentence, to avoid noisy false positives.
