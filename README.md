# Writing skill: readability checker for coding agents

A [Claude skill](SKILL.md) that checks the readability of English
prose and Markdown files and reports problems **sentence by
sentence**, so a coding agent (Claude, or any agent that can run a
script and edit text) can revise only what needs revising.

Instead of a single opaque grade, the checker prints:

1. how to apply its suggestions (they are voluntary — preserve
   meaning and precision, never game the formulas),
2. overall statistics (counts, the classic grade formulas and their
   consensus mean, and word-familiarity coverage), and
3. only the sentences with issues, each followed by bulleted
   suggestions — long/dense sentences, hard or uncommon words,
   jargon that has a simpler replacement, passive voice.

Sentences with no issues are not printed. Words that turn out to be
correct in context (names, technical terms) can be added to a
persistent ignore list (`~/.writing-ignore.csv`) so later checks
stay quiet about them.

For the agent-facing instructions, see **[SKILL.md](SKILL.md)**.
This README is the human overview.

## Quick start

The checker needs only Python 3 (standard library). Optionally,
installing spaCy improves sentence splitting, lemmatisation, and
enables POS-aware, passive-voice, and procedural-sentence checks:

```sh
python3 scripts/check.py path/to/file.md
python3 scripts/check.py --target-grade 8 path/to/file.md   # general-public target
python3 scripts/check.py --add-ignore serendipity path/to/file.md
```

Optional spaCy backend (auto-detected):

```sh
pip install spacy
python3 -m spacy download en_core_web_sm
```

## Example output (abbreviated)

```text
OVERALL STATISTICS
Words: 63
Sentences: 5
Average sentence length: 12.60 words
Average syllables per word: 1.68
Scores:
  Automated Readability Index: 7.97
  Coleman-Liau: 10.69
  Flesch-Kincaid Grade: 9.18
  Flesch Reading Ease: 51.70 (0-100, higher is easier)
  Gunning Fog: 11.39
  SMOG: 11.21
  Linsear Write: 7.30
  FORCAST: 10.00
Classic consensus grade (mean of ARI, Coleman-Liau, Flesch-Kincaid,
Gunning Fog, SMOG): 10.09 (median 10.69, range 7.97-11.39, std dev 1.47)
Word familiarity (content words, n=61): tier 1 (core) 88.5%,
tier 2 3.3%, tier 3 (less common) 6.6%, not listed 1.6%
Verdict: consensus grade 10.09 is above the target of 10.

SENTENCES TO REVIEW (2 of 5 sentences have suggestions)

3. [line 2] "You should utilize the facilities in order to achieve a number of objectives."
   - Wording: 'utilize' could be 'use'.
   - Wording: 'in order to' could be 'to'.
   - Wording: 'a number of' could be 'some'.

4. [line 3] "The implementation of the methodology utilized in the
   aforementioned documentation necessitates further elaboration."
   - Hard or uncommon word(s): 'aforementioned' (tier 3 (less common),
     5 syll.); …
   - Wording: 'methodology' could be 'method'.
```

## How it works

### Scores

All formulas are computed in `scripts/check.py` in pure Python,
including a syllable counter ported from the reference Go
`readability` program (86.7% exact / 99.6% within one syllable
against a CMU-dictionary sample — the same quality as the Go
version, and identical scores to it on plain text). The headline
number is the **classic consensus grade**: the mean of the
Automated Readability Index, Coleman-Liau, Flesch-Kincaid Grade,
Gunning Fog, and SMOG. Flesch Reading Ease, Linsear Write, and
FORCAST are also reported.

Dale-Chall and Spache are **not** reported. Their word lists are
not available for redistribution, so this skill substitutes a
familiarity diagnostic built from its own tiered vocabulary
(share of content words in tier 3 or unlisted). On a 700-excerpt
sample of the CLEAR corpus (teacher-rated easiness), the consensus
grade correlated at r ≈ −0.55 with human judgements — as good as
the best single classic formula (SMOG, −0.56) — while a
Dale-Chall-style score built purely from tier coverage was weaker
(r ≈ −0.37), which is why tiers are used for per-word flags and
coverage statistics rather than as the headline grade.

Default target: consensus grade ≤ 10 — roughly grade 8–10 suits
complex material aimed at general readers; use `--target-grade 8`
for general-public text.

### Word familiarity: the tier lists

`data/vocab.tsv` combines three corpus-derived lemma lists
(17,639 entries) with a `tier` column recording how common each
lemma is:

| Tier | Lemmas | Meaning |
|---|---|---|
| 1 | 3,000 | Core vocabulary (most familiar) |
| 2 | 2,000 | Extended/common vocabulary |
| 3 | 12,639 | Reference tail: known but less common English |

Tier 3 matters twice: its words still count toward the
"unfamiliar" share, but a *single* tier-3 word does not flag a
sentence — only clusters of hard words, hard words (≥ 3 syllables
or ≥ 8 letters) missing from all tiers, or tier-3 long words in an
already difficult sentence are listed. That keeps everyday prose
quiet (a plain instructional text flags 0 sentences; the easiest
CLEAR excerpts flag ~10% of sentences, the hardest ~65%).

Each entry also carries the part-of-speech tags attested for the
lemma in the source corpus. POS matching at run time is lenient
(the lists were built with spaCy's large model, the checker runs
the small one, and strict matching falsely flagged ordinary words
such as *contain*/*build*), so a listed lemma counts as known
regardless of the tag the runtime model assigns.

### Per-sentence suggestions

A sentence is listed only if it has at least one of:

- **length**: > 30 words (> 40 for procedural/imperative sentences
  such as recipe steps), or 26–30 words when also dense or
  rare-word heavy;
- **hard words**: a word missing from all tiers with ≥ 3 syllables
  or ≥ 8 letters, or ≥ 2 rare words (unlisted + tier-3 long) in
  one sentence;
- **replaceable wording**: a phrase from `data/replacements.tsv`
  (242 jargon → plain-English pairs adapted from plainlanguage.gov,
  e.g. *utilize* → *use*), reported once per phrase per document;
- **passive voice** in a > 25-word sentence (spaCy backend), or
  passive voice noted whenever the sentence is listed anyway.

Bullets also call out very long tier-2 words and give a
replacement suggestion for unlisted words that appear in the
replacement list. Headings and sentences under 4 words are never
flagged.

### Markdown handling and backends

Only prose is analysed: YAML frontmatter, fenced code blocks,
tables, and HTML comments are dropped; headings and list items
are separate blocks; paragraph lines are joined. Inline links,
emphasis markers, and HTML tags are unwrapped. Scores on files
with heavy code/tables therefore differ from whole-file counters
(such as the Go reference program) **by design** — on plain text
the fallback backend reproduces the Go program's counts and
scores exactly.

With spaCy, sentences are the parser's segmentation
(`en_core_web_sm`); without it, a rule-based splitter (abbreviation
and decimal handling, closing-quote rules) and a suffix-based
lemmatiser are used.

## Files

| File | Purpose |
|---|---|
| `SKILL.md` | Agent instructions (the skill itself). |
| `README.md` | This human overview. |
| `scripts/check.py` | The checker (stdlib core, optional spaCy). |
| `scripts/build_vocab.py` | Regenerates `data/vocab.tsv` from the tier sources in `data/sources/` when they are present (research inputs, not shipped). |
| `data/vocab.tsv` | Combined tier vocabulary: `lemma`, `pos`, `tier`. |
| `data/replacements.tsv` | Jargon → plain-English pairs (`don't say`, `say`). |
| `tests/test_check.py` | Unit/end-to-end tests (stdlib only). |
| `NOTICE` | Attribution and licence notes for the data files. |

The CLEAR corpus, the reference Go program, and the several
research notes used during development are **not** part of this
skill: they are listed in `.gitignore` and were used only to
calibrate thresholds and verify scores.

## Tests

```sh
python3 -m unittest discover -s tests
```

## Licences

- Code: MIT (see `LICENSE`).
- Tier vocabulary (`data/vocab.tsv`): CC BY-SA 4.0 — derived from
  word counts over FineWeb-Edu, Wikimedia, and Stack Exchange
  content; see `NOTICE`. No corpus text is included.
- `data/replacements.tsv`: CC0 (adapted from plainlanguage.gov,
  U.S. federal public domain).
