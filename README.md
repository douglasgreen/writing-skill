# Sentence Length and Vocabulary Checker

`check_readability.py` checks prose in two independent ways and prints
instructions for a chatbot or editor, followed by diagnostics:

1. **Sentence length** — flags every sentence or sentence fragment longer than
   a word limit. The default limit is 35 words.
2. **Vocabulary** — flags every word that is not in `.vocab-list`, regardless
   of word length, along with how often it occurs in the document.

The script has no third-party dependencies and runs on Python 3.10 or newer.

## Quick start

The checker needs a `.vocab-list` in the current directory or one of its
parents; see [Finding the vocabulary file](#finding-the-vocabulary-file).
Alternatively, pass a file explicitly with `--vocab-file`.

```bash
# Check a text file (the limit defaults to 35 words)
python3 check_readability.py draft.txt

# Set a different word limit
python3 check_readability.py --limit=30 draft.txt

# Check the Excerpt column of a CSV file (for example, the CLEAR corpus)
python3 check_readability.py clear/CLEAR_corpus_final.csv

# Check Markdown files, such as a wiki
python3 check_readability.py ghp.wiki/home.md

# Read from standard input
cat draft.txt | python3 check_readability.py

# Check a one-off sentence
python3 check_readability.py \
  --text "The customer-facing implementation requires considerably detailed documentation."
```

### Options

| Option | Description |
| --- | --- |
| `--limit=WORD_COUNT` | Maximum allowed words per sentence or fragment. Default: `35`. |
| `--vocab-file=PATH` | Use a specific vocabulary file instead of searching for `.vocab-list`. |
| `--ignore-file=PATH` | Older name for `--vocab-file`; still accepted. |
| `--text=TEXT` | Check literal text. May be repeated. |
| `FILE ...` | Text or CSV files to check. `-` reads standard input. |

When reading a CSV file, the script checks the `Excerpt` column when present,
then falls back to other likely text columns. With no file arguments, it reads
from standard input.

## Sentence length check

Sentences are split at periods, exclamation marks, question marks, colons, and
semicolons. A sentence or fragment is flagged when it contains more than
`--limit` words.

- Colons and semicolons end a unit. For example, `This is one fragment; this is
  another.` produces two units, each checked separately.
- Words are formed from letters and digits, with internal apostrophes allowed
  (`don't`, `law's`). Hyphenated compounds count as separate words:
  `snow-white` counts as `snow` and `white`.
- Words containing a digit (`0`–`9`), such as `2026`, `3D`, or `h264`, are
  treated as data or identifiers and are not counted.
- Each piece of detected technical text counts as **one word**: a URL, an email
  address, an XML/HTML tag, a Markdown link, or a backtick code span.
- Common abbreviations and initials such as `Mr.`, `e.g.`, and `J. R. R.` are
  not treated as sentence ends.

The default limit of 35 words is a starting point. Use `--limit` to make the
check stricter or looser.

## Vocabulary check

Every word in the checked prose is looked up in the vocabulary list, not just
long words. A word in the list is accepted; a word not in the list is printed
for review, no matter how short or long it is.

- Matching is case-insensitive. `Symfony` matches `symfony`.
- A possessive is accepted when its base word is: `university's` is accepted
  when `university` is listed.
- Hyphenated entries also register each part, matching how text is split into
  words.
- Technical text is skipped automatically, as described below.
- Words containing a digit (`0`–`9`), such as `2026`, `3D`, or `h264`, are
  treated as data or identifiers and are skipped.
- Occurrences are counted across all checked files and literal `--text` input.
  Case variants are combined, and words are printed in lowercase.
- The list is sorted by descending count, then alphabetically for ties.

## Finding the vocabulary file

The file is named `.vocab-list`. The script searches for it in the current
directory, then in each parent directory. The first file found is used and the
search stops; a file in a higher directory is ignored when a nearer one exists.
If no `.vocab-list` is found, the script reports an error and exits with
status `2`.

Use `--vocab-file PATH` to point at a specific file instead. The older
`--ignore-file PATH` name is still accepted as an alias.

The vocabulary file contains words that are well known in the current context,
such as common words, proper names, and accepted domain jargon:

```text
# One word per line. Comments and blank lines are allowed.
the
and
customer
commonlit
gleim
symfony
xhtml
```

- Words of any length are allowed.
- Entries should be lowercase.
- Matching is case-insensitive, so an existing uppercase entry still works.
- Blank lines and lines starting with `#` are ignored.
- Entries may also be separated by whitespace or commas on a line.

The vocabulary file should be updated **before** revising text, then the
checker rerun so the new terms no longer appear in the diagnostics.

A starter vocabulary list for English is provided in `data/english.csv`. It
contains words of seven or more letters, so for the vocabulary check you will
usually want to add shorter common words and copy or extend it as your
project's `.vocab-list`.

## Automatically handled technical text

Technical text is detected before sentence splitting and word counting. Each
technical item counts as **one word** toward the sentence length and is never
listed as a vocabulary word. Its internal words are not counted separately.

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
items are not merged into one artificially long sentence. Markdown markers are
not counted as words.

Technical text does not need to be added to the vocabulary file. Technical
identifiers that are *not* formatted as code, such as `SC-BROWSER-01` or
non-backticked domain terms, still count normally; add those to the vocabulary
file if they should be accepted.

## Output

The script prints the **Instructions for the chatbot** first — the
vocabulary-list location, the word limit, the sentence-splitting rules, the
vocabulary-file update step, guidance on when text should be left unchanged,
and the rerun/verify step. The instructions are followed by two diagnostic
sections, in this order.

The **Vocabulary check** lists every unrecognized word and its count, most
frequent first:

```text
Vocabulary check
----------------
Words not in /project/.vocab-list (3 distinct, 5 total), most frequent first:
    3  implementation
    1  considerably
    1  documentation
```

The **Sentence length check** lists every unit above the limit, in document
order, with its word count:

```text
Sentence length check
---------------------
Checked 4 sentences and fragments against the limit of 25 words; 2 exceed the limit.

27 words: The customer-facing implementation requires considerably detailed documentation.
26 words: Another sentence that keeps going and going well past the limit.
```

If either check finds nothing, that section prints a success message instead.

## Design notes and limitations

- The checker does not modify the input text. It is intended to guide a
  separate editing pass.
- It exits with status `0` after a successful check, even when it reports
  vocabulary words or long sentences. Missing or unreadable input, a missing
  `.vocab-list`, or an unreadable `--vocab-file` exits with status `2`.
- Natural-language sentence boundaries are inherently ambiguous. Abbreviation
  handling covers common cases, but unusual abbreviations may split or merge
  units incorrectly.
- Colons and semicolons are always treated as boundaries, including in rare
  non-prose uses such as times (`10:30`).
- Non-code technical terms, unusual identifiers, and domain-specific
  abbreviations still need to be listed in `.vocab-list`.
- Full URLs and formatted Markdown remain visible in the diagnostic sentence
  text, even though their contents are excluded from the checks.

## Testing

The script can be tested against the CLEAR corpus excerpts and the Markdown
samples in `ghp.wiki/`:

```bash
python3 check_readability.py clear/CLEAR_corpus_final.csv
python3 check_readability.py ghp.wiki/*.md
```

The important checks are that technical text is not listed as vocabulary, that
case-insensitive vocabulary entries disappear from the diagnostics, that words
of every length are checked, and that every remaining flagged sentence or
fragment has a clear reason to be revised or left as is.
