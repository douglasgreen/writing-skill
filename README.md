# Modified LIX Readability Checker

`check_readability.py` checks prose one sentence at a time with a modified
[LIX](https://en.wikipedia.org/wiki/Lix_(readability_test))
(*läsbarhetsindex*) score. It prints instructions for a chatbot or editor,
followed by diagnostics showing every sentence that exceeds a difficulty
limit and the long words that caused it.

The script has no third-party dependencies and runs on Python 3.10 or newer.

## Formula

The standard LIX formula is:

```text
LIX = A / B + (C * 100) / A
```

For this checker, each sentence is evaluated independently:

- `A` is the number of words in the sentence.
- `B` is `1 + the number of colons` in the sentence. The sentence's initial
  capital and terminal punctuation count as the same single period, not two.
- `C` is the number of long words, where a long word has more than 6 letters.

Lower scores are easier. A common medium-difficulty limit is around 40.

Hyphenated compounds are split into separate words: `snow-white` counts as
`snow` and `white`, and each part is checked against the 6-letter threshold.

## Quick start

```bash
# Check a plain text file
python3 check_readability.py --limit=40 draft.txt

# Check the Excerpt column of a CSV file (for example, the CLEAR corpus)
python3 check_readability.py --limit=40 clear/CLEAR_corpus_final.csv

# Check Markdown files, such as a wiki
python3 check_readability.py --limit=40 ghp.wiki/home.md

# Read from standard input
cat draft.txt | python3 check_readability.py --limit=40

# Check a one-off sentence
python3 check_readability.py --limit=40 \
  --text "The customer-facing implementation requires considerably detailed documentation."
```

### Options

| Option | Description |
| --- | --- |
| `--limit=N` | Maximum allowed LIX score per sentence. Default: `40`. |
| `--ignore-file=PATH` | Use a different ignore list instead of `~/.writing-ignore`. |
| `--text=TEXT` | Check literal text. May be repeated. |
| `FILE ...` | Text or CSV files to check. `-` reads standard input. |

When reading a CSV file, the script checks the `Excerpt` column when present,
then falls back to other likely text columns. With no file arguments, it reads
from standard input.

## Automatically ignored technical text

Technical text is detected before sentence splitting and word counting. Each
inline technical item counts as **one word** toward `A`, is never checked for
length, and is never listed as a word to revise. Its internal words are not
counted separately.

The following are handled automatically:

- Markdown links and images, including their label and URL
- Bare URLs, angle-bracket autolinks, and root-relative paths such as
  `/account/register.php`
- Email addresses and `@mentions`
- XML/HTML tags and HTML comments
- Inline code spans in backticks
- Fenced code blocks in backticks or tildes

Standalone technical lines, such as a line containing only a link or a code
block, are not treated as prose sentences.

Markdown structure is also recognized: headings, list items, numbered items,
task checkboxes, blockquotes, and table rows start new units, so adjacent
items are not merged into one artificially long sentence. Markdown markers
are not counted as words.

Technical text does not need to be added to the ignore file. Technical
identifiers that are *not* formatted as code, such as `SC-BROWSER-01` or
non-backticked domain terms, still count normally; add those to the ignore
file if they should be left alone.

## The ignore file

The default ignore file is `~/.writing-ignore`. It contains words that are
well known in the current context, such as proper names and accepted domain
jargon:

```text
# One term per line. Comments and blank lines are allowed.
commonlit
gleim
symfony
xhtml
```

- Entries should be lowercase.
- Matching is case-insensitive, so an existing uppercase entry still works.
- Ignored words are not counted as long words and are not printed as words to
  revise.
- Hyphenated entries also register each part, matching how the text is split.
- A missing ignore file is treated as an empty list.

The ignore file should be updated **before** revising text, then the checker
should be rerun so the new terms are excluded from the diagnostics.

A default .writing-ignore file for English is provided in `data/english.csv`
to help you get started, or you can customize your own.

## Output

The script prints two sections, in this order:

1. **Instructions for the chatbot** — the goal, the ignore-file step, guidance
   on when a flagged sentence should be left unchanged, and the rerun/verify
   step.
2. **Diagnostic results** — every sentence above the limit, its LIX score and
   `A`/`B`/`C` breakdown, followed by a bulleted list of its non-ignored long
   words.

For example:

```text
LIX 83.0 (A=8, B=1, C=6): The customer-facing implementation requires considerably detailed documentation.
- customer
- implementation
- requires
- considerably
- detailed
- documentation
```

If no sentence exceeds the limit, the script prints a success message instead
of a list.

## Design notes and limitations

- The checker does not modify the input text. It is intended to guide a
  separate editing pass.
- It always exits with status `0` after a successful check, even when
  sentences exceed the limit. Missing or unreadable input exits with status
  `2`.
- Sentence splitting handles common abbreviations such as `Mr.`, `e.g.`,
  `i.e.`, `a.m.`, and `p.m.`, but natural-language sentence boundaries are
  inherently ambiguous.
- Non-code technical terms, unusual identifiers, and domain-specific
  abbreviations still need to be listed in `~/.writing-ignore`.
- Full URLs and formatted Markdown remain visible in the diagnostic sentence
  text, even though their contents are excluded from the score.

## Testing

The script can be tested against the CLEAR corpus excerpts and the Markdown
samples in `ghp.wiki/`:

```bash
python3 check_readability.py --limit=40 clear/CLEAR_corpus_final.csv
python3 check_readability.py --limit=40 ghp.wiki/*.md
```

The important checks are that technical text is not listed as long words,
case-insensitive ignore terms disappear from the diagnostics, and every
remaining flagged sentence has a clear reason to be revised or left as is.
