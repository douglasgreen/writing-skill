#!/usr/bin/env python3
"""Check per-sentence readability with a modified LIX test.

LIX (läsbarhetsindex) is normally

    LIX = A / B + (C * 100) / A

where A is the number of words, B is the number of periods/clauses
(defined by a period, colon, or capital first letter), and C is the
number of long words (more than 6 letters).  Hyphenated compounds
are counted as separate words, so "snow-white" is "snow" plus
"white" and each part is checked against the long-word threshold.

This script applies the formula to one sentence at a time.  For a
single sentence, its capital first letter and terminal punctuation
count as 1 toward B (not 2), and each colon in the sentence adds 1
to B, so B = 1 + (number of colons in the sentence).

Words listed in ``~/.writing-ignore`` (one per line; blank lines and
``#`` comments are allowed) are treated as well-known in context --
proper names, accepted domain jargon, and the like.  Entries are
matched case-insensitively, so they should be written in lowercase.
They are not counted as long words and are not printed as words to
revise.

Technical text is detected automatically and never contributes to
the long-word count or the list of words to revise.  Each detected
item counts as one word toward A, and the text inside it is not
split into separate words.  Detected items include:

* Markdown links and images, including their label and URL.
* Bare URLs, angle-bracket autolinks, and root-relative paths.
* Email addresses and @mentions.
* XML/HTML tags and comments.
* Inline code spans and fenced code blocks wrapped in backticks
  (or tildes).

Markdown block markers (headings, list numbers/bullets, task boxes,
blockquotes, and table pipes) are treated as structure rather than
prose.  Headings, table rows, and list items start new units so two
adjacent items are not merged into one long sentence.

Usage examples:

    python3 check_readability.py --limit=40 draft.txt
    python3 check_readability.py --limit=40 clear/CLEAR_corpus_final.csv
    python3 check_readability.py --limit=40 ghp.wiki/home.md
    python3 check_readability.py --limit=40 --text "A long sentence ..."
    cat draft.txt | python3 check_readability.py --limit=40

CSV files containing an ``Excerpt`` column (as in the CLEAR corpus)
have that column checked.  With no file argument, text is read from
standard input.
"""

from __future__ import annotations

import argparse
import bisect
import csv
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

# A word token: letters/digits, optionally joined internally by an
# apostrophe ("don't", "law's").  Hyphens are separators, so a
# compound such as "snow-white" yields two words, "snow" and "white".
# Surrounding punctuation is not part of the token.
TOKEN_RE = re.compile(r"[^\W_]+(?:['’][^\W_]+)*", re.UNICODE)

# Fills technical text while keeping the text length and, therefore,
# every character offset unchanged.  It is not a word character and
# is not sentence punctuation, so masked text is invisible to both
# word counting and sentence splitting.
TECH_FILLER = "\u00a7"

# Abbreviations after which a period normally does not end a sentence.
# Titles are followed by a (capitalised) name in the same sentence.
_TITLE_ABBREVIATIONS = {
    "mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "rev", "hon",
    "pres", "sen", "rep", "gov", "gen", "col", "capt", "lt", "maj",
    "sgt", "fr", "br",
}
# Other abbreviations: the period is suppressed mainly when what
# follows continues the sentence (lowercase or a digit, as in
# "e.g. apples" or "Jan. 5").
_OTHER_ABBREVIATIONS = {
    "etc", "vs", "approx", "dept", "fig", "figs", "no", "nos", "vol",
    "pp", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep",
    "sept", "oct", "nov", "dec", "ave", "blvd", "rd", "est", "appt",
    "al", "ca",
}

_CLOSERS = "\"'”’)]"
_TERMINAL = ".!?"

# Markdown block structure ------------------------------------------------

# Prefixes that are formatting, not prose.  They are replaced with
# spaces before counting words.  Indentation is handled separately.
_BLOCK_PREFIX_RE = re.compile(
    r"(?:#{1,6}[ \t]+"  # ATX heading
    r"|>[ \t]*"  # blockquote
    r"|[-*+][ \t]+"  # bullet list
    r"|\d+[.)][ \t]+"  # ordered list
    r"|\[[ xX]\][ \t]+)"  # task checkbox
)
_HORIZONTAL_RULE_RE = re.compile(r"^[ \t]{0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
_TABLE_SEPARATOR_RE = re.compile(r"^[ \t]*\|?[ \t:|-]*-[ \t:|-]*\|?[ \t]*$")

# Technical text patterns ------------------------------------------------

_FENCE_OPEN_RE = re.compile(r"(?m)^[ \t]*(`{3,}|~{3,})[^\n]*$")
_MARKDOWN_LINK_RE = re.compile(
    r"!?\[[^\]\n]*\]\([^()\n]*(?:\([^()\n]*\)[^()\n]*)*\)"
)
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_HTML_TAG_RE = re.compile(
    r"</?[A-Za-z][A-Za-z0-9:_.-]*(?:[ \t][^<>\n]*?)?/?[ \t]*>"
)
_ANGLE_AUTOLINK_RE = re.compile(r"<(?:https?://|ftp://|mailto:)[^<>\s]+>")
_URL_RE = re.compile(
    r"(?i)(?<!\w)(?:https?://|ftp://|www\.|mailto:)[^\s<>\"'`\]]+"
)
_EMAIL_RE = re.compile(
    r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![\w.-])"
)
_MENTION_RE = re.compile(r"(?<![\w@])@[A-Za-z0-9][A-Za-z0-9._-]*")
_ROOT_PATH_RE = re.compile(
    r"(?<![\w/<>:.-])/(?:[\w.~%+-]+/)*[\w.~%+-]+"
    r"(?:\?[^\s<>\"'`]*)?(?:#[^\s<>\"'`]*)?"
)


@dataclass(frozen=True)
class TechnicalSpan:
    """A span of technically formatted text in the original input."""

    start: int
    end: int
    kind: str


@dataclass
class SentenceResult:
    sentence: str
    lix: float
    word_count: int  # A
    period_count: int  # B
    long_word_count: int  # C (non-ignored long words, with repeats)
    long_words: list[str]  # non-ignored long words, de-duplicated


@dataclass
class PreparedText:
    """A text prepared for analysis at identical character offsets."""

    display: str  # markdown markers blanked; technical text still visible
    masked: str  # technical text replaced by TECH_FILLER
    ranges: list[tuple[int, int]] = field(default_factory=list)
    technical_counts: list[int] = field(default_factory=list)


def load_ignore_words(path: Path | None = None) -> set[str]:
    """Load ignored words from ~/.writing-ignore (or *path*).

    One word per line is the expected format, but entries separated
    by whitespace or commas on a line are also accepted.  Blank
    lines and ``#`` comments are skipped.  A missing file yields an
    empty set.  Entries are lowercased so matching is always
    case-insensitive.  Hyphenated entries also register each part,
    matching the way hyphenated text is split into words.
    """
    if path is None:
        path = Path.home() / ".writing-ignore"
    else:
        path = path.expanduser()
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except (FileNotFoundError, OSError):
        return set()

    ignored: set[str] = set()
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        # Drop an inline comment, if any.
        line = line.split(" #", 1)[0]
        for entry in re.split(r"[,\s]+", line):
            cleaned = entry.strip("\"“”‘’()[]{}<>.;:")
            if not cleaned:
                continue
            ignored.add(cleaned.lower())
            # Hyphenated compounds are separate words elsewhere, so
            # register their parts as ignored words as well.
            for part in re.split(r"[-\u2010\u2011]", cleaned):
                part = part.strip("\"“”‘’()[]{}<>.;:")
                if part:
                    ignored.add(part.lower())
    return ignored


def _is_ignored(token: str, ignored: set[str]) -> bool:
    lowered = token.lower()
    if lowered in ignored:
        return True
    # "university's" should be ignored if "university" is.
    for suffix in ("'s", "’s"):
        if lowered.endswith(suffix) and lowered[: -len(suffix)] in ignored:
            return True
    return False


def _letter_count(token: str) -> int:
    return sum(1 for char in token if char.isalpha())


# Technical-text detection -----------------------------------------------


def _mark_occupied(occupied: bytearray, start: int, end: int) -> None:
    occupied[start:end] = b"\x01" * (end - start)


def _is_occupied(occupied: bytearray, start: int, end: int) -> bool:
    return 1 in occupied[start:end]


def _find_fenced_code_spans(
    text: str, occupied: bytearray
) -> list[TechnicalSpan]:
    spans: list[TechnicalSpan] = []
    for match in _FENCE_OPEN_RE.finditer(text):
        if _is_occupied(occupied, match.start(), match.end()):
            continue
        fence = match.group(1)
        char = fence[0]
        minimum = len(fence)
        closing_re = re.compile(
            rf"(?m)^[ \t]*{re.escape(char)}{{{minimum},}}[ \t]*$"
        )
        closing = closing_re.search(text, match.end())
        if closing is None:
            # An unclosed fence is ambiguous; leave it to other rules
            # rather than swallowing the rest of the document.
            continue
        span = TechnicalSpan(match.start(), closing.end(), "fence")
        spans.append(span)
        _mark_occupied(occupied, span.start, span.end)
    return spans


def _find_markdown_link_spans(
    text: str, occupied: bytearray
) -> list[TechnicalSpan]:
    spans: list[TechnicalSpan] = []
    for match in _MARKDOWN_LINK_RE.finditer(text):
        if _is_occupied(occupied, match.start(), match.end()):
            continue
        span = TechnicalSpan(match.start(), match.end(), "link")
        spans.append(span)
        _mark_occupied(occupied, span.start, span.end)
    return spans


def _find_inline_code_spans(
    text: str, occupied: bytearray
) -> list[TechnicalSpan]:
    """Find Markdown code spans with matching backtick runs."""
    spans: list[TechnicalSpan] = []
    length = len(text)
    index = 0
    while index < length:
        if text[index] != "`" or occupied[index]:
            index += 1
            continue
        run = 1
        while index + run < length and text[index + run] == "`":
            run += 1
        search_at = index + run
        found_end: int | None = None
        while True:
            close = text.find("`" * run, search_at)
            if close == -1:
                break
            close_end = close
            while close_end < length and text[close_end] == "`":
                close_end += 1
            # A closing run must be exactly as long as the opener.
            if close_end - close == run and "\n\n" not in text[search_at:close]:
                found_end = close_end
                break
            search_at = close_end
        if found_end is None:
            index += run
            continue
        span = TechnicalSpan(index, found_end, "code")
        spans.append(span)
        _mark_occupied(occupied, span.start, span.end)
        index = found_end
    return spans


def _find_pattern_spans(
    pattern: re.Pattern[str],
    text: str,
    occupied: bytearray,
    kind: str,
    *,
    trim_url_punctuation: bool = False,
) -> list[TechnicalSpan]:
    spans: list[TechnicalSpan] = []
    for match in pattern.finditer(text):
        start, end = match.span()
        if _is_occupied(occupied, start, end):
            continue
        if trim_url_punctuation:
            end = _trim_url_end(text, start, end)
            if end <= start:
                continue
        span = TechnicalSpan(start, end, kind)
        spans.append(span)
        _mark_occupied(occupied, span.start, span.end)
    return spans


def _trim_url_end(text: str, start: int, end: int) -> int:
    """Drop sentence punctuation that is not part of a URL."""
    while end > start and text[end - 1] in ".,;:!?":
        end -= 1
    for opener, closer in (("(", ")"), ("[", "]"), ("{", "}")):
        while (
            end > start
            and text[end - 1] == closer
            and text.count(closer, start, end) > text.count(opener, start, end)
        ):
            end -= 1
    return end


def _merge_overlapping_spans(spans: list[TechnicalSpan]) -> list[TechnicalSpan]:
    """Merge overlapping spans so nested technical text counts once."""
    merged: list[TechnicalSpan] = []
    for span in sorted(spans, key=lambda item: (item.start, -item.end)):
        if merged and span.start < merged[-1].end:
            previous = merged[-1]
            merged[-1] = TechnicalSpan(
                previous.start,
                max(previous.end, span.end),
                previous.kind,
            )
        else:
            merged.append(span)
    return merged


def find_technical_spans(text: str) -> list[TechnicalSpan]:
    """Find all technical spans, outermost constructs first."""
    occupied = bytearray(len(text))
    spans: list[TechnicalSpan] = []
    spans.extend(_find_fenced_code_spans(text, occupied))
    spans.extend(_find_markdown_link_spans(text, occupied))
    spans.extend(_find_inline_code_spans(text, occupied))
    spans.extend(
        _find_pattern_spans(_HTML_COMMENT_RE, text, occupied, "html")
    )
    spans.extend(
        _find_pattern_spans(_ANGLE_AUTOLINK_RE, text, occupied, "url")
    )
    spans.extend(_find_pattern_spans(_HTML_TAG_RE, text, occupied, "html"))
    spans.extend(
        _find_pattern_spans(
            _URL_RE, text, occupied, "url", trim_url_punctuation=True
        )
    )
    spans.extend(
        _find_pattern_spans(
            _EMAIL_RE, text, occupied, "email", trim_url_punctuation=True
        )
    )
    spans.extend(
        _find_pattern_spans(
            _MENTION_RE, text, occupied, "mention", trim_url_punctuation=True
        )
    )
    spans.extend(
        _find_pattern_spans(
            _ROOT_PATH_RE,
            text,
            occupied,
            "path",
            trim_url_punctuation=True,
        )
    )
    return _merge_overlapping_spans(spans)


def _mask_technical_text(text: str, spans: list[TechnicalSpan]) -> str:
    """Replace technical text with filler at identical offsets."""
    if not spans:
        return text
    chars = list(text)
    for span in spans:
        for index in range(span.start, span.end):
            if not chars[index].isspace():
                chars[index] = TECH_FILLER
    return "".join(chars)


# Markdown structure ------------------------------------------------------


def _blank_range(chars: list[str], start: int, end: int) -> None:
    for index in range(start, end):
        if chars[index] not in "\r\n":
            chars[index] = " "


def _prepare_markdown(
    text: str, spans: list[TechnicalSpan]
) -> tuple[str, set[int]]:
    """Blank markdown block markers and note block boundaries.

    The returned text has exactly the same length as *text*, so
    offsets into the original remain valid.  Block boundaries are
    offsets at which a new unit (heading, list item, table row, and
    so on) starts, so adjacent items are not merged.
    """
    chars = list(text)
    boundaries: set[int] = set()

    protected = bytearray(len(text))
    for span in spans:
        _mark_occupied(protected, span.start, span.end)
        if span.kind == "fence":
            # Keep code blocks separate from surrounding prose.
            boundaries.add(span.start)
            boundaries.add(span.end)

    offset = 0
    for line in text.splitlines(keepends=True):
        raw = line.rstrip("\r\n")
        line_end = offset + len(line)
        stripped = raw.lstrip(" \t")
        first = offset + (len(raw) - len(stripped))
        if stripped and not protected[first]:
            if _HORIZONTAL_RULE_RE.match(raw):
                _blank_range(chars, offset, offset + len(raw))
                boundaries.add(first)
                boundaries.add(line_end)
                offset = line_end
                continue

            if stripped.startswith("|"):
                pipe = raw.index("|")
                _blank_range(chars, offset + pipe, offset + pipe + 1)
                if _TABLE_SEPARATOR_RE.match(raw):
                    _blank_range(chars, first, offset + len(raw))
                boundaries.add(first)
                boundaries.add(line_end)
                offset = line_end
                continue

            position = 0
            heading = False
            while position < len(raw):
                indent = re.match(r"[ \t]*", raw[position:])
                assert indent is not None
                marker_at = position + indent.end()
                marker = _BLOCK_PREFIX_RE.match(raw, marker_at)
                if marker is None:
                    break
                _blank_range(chars, offset + marker_at, offset + marker.end())
                if marker.group(0).lstrip().startswith("#"):
                    heading = True
                position = marker.end()

            if position:
                boundaries.add(first)
                if heading:
                    # A heading is a complete block even without a
                    # following blank line.
                    boundaries.add(line_end)
        offset = line_end

    return "".join(chars), boundaries


# Sentence splitting ------------------------------------------------------


def _word_before(text: str, index: int) -> str:
    """Return the alphanumeric word immediately before text[index]."""
    end = index
    while end > 0 and text[end - 1].isalnum():
        end -= 1
    return text[end:index]


def _is_abbreviation_period(text: str, index: int) -> bool:
    """True if the '.' at *index* is likely not a sentence end."""
    word = _word_before(text, index)
    if not word:
        return False
    # A single capital letter is an initial ("J. R. R. Tolkien").
    if len(word) == 1 and word.isupper():
        return True
    # The second period in "e.g." / "i.e." follows a single lowercase
    # letter that itself follows a period.  Check the two-letter form
    # explicitly so "a.m." and "p.m." still end sentences normally.
    if len(word) == 1 and word.islower():
        if text[max(0, index - 3) : index].lower() in ("e.g", "i.e"):
            return True
    lowered = word.lower()
    if lowered in _TITLE_ABBREVIATIONS:
        return True
    if lowered in _OTHER_ABBREVIATIONS:
        following = text[index + 1 :].lstrip()
        # "..., e.g. apples ..." / "Jan. 5 ..." continue the sentence;
        # "etc. The ..." ends it (following word capitalised).
        return not following or following[0].islower() or following[0].isdigit()
    return False


def split_sentence_ranges(
    text: str, boundaries: set[int] | None = None
) -> list[tuple[int, int]]:
    """Return (start, end) offsets of sentences in *text*.

    A sentence ends at '.', '!' or '?' (plus any closing quotes or
    brackets) when what follows starts a new sentence, at a blank
    line, at a Markdown block boundary, or at the end of the text.
    Colons and semicolons do not end a sentence.  Common
    abbreviations and initials are not treated as sentence ends.
    """
    boundaries = boundaries or set()
    ranges: list[tuple[int, int]] = []
    start = 0
    index = 0
    length = len(text)

    def close(at: int) -> None:
        if at > start and text[start:at].strip():
            ranges.append((start, at))

    while index < length:
        if index in boundaries and index > start:
            if text[start:index].strip():
                close(index)
                start = index

        char = text[index]

        # A blank line ends any fragment that has no terminal mark.
        if char == "\n":
            ahead = index + 1
            newlines = 1
            while ahead < length and text[ahead] in " \t\r\n":
                if text[ahead] == "\n":
                    newlines += 1
                ahead += 1
            if newlines >= 2:
                close(index)
                start = ahead
                index = ahead
                continue
            index += 1
            continue

        if char in _TERMINAL:
            # Consume a run of terminal punctuation ("...", "?!", ".")
            # and any closing quotes/brackets after it.
            end = index + 1
            while end < length and text[end] in _TERMINAL:
                end += 1
            run = text[index:end]
            while end < length and text[end] in _CLOSERS:
                end += 1

            is_single_period = run == "."
            if is_single_period and _is_abbreviation_period(text, index):
                index = end
                continue

            if end >= length:
                close(end)
                start = end
                index = end
                continue

            # No whitespace after the punctuation ("3.5", "U.S.A.",
            # a URL) means this cannot be a sentence boundary.
            if not text[end].isspace():
                index = end
                continue

            # Look at the next non-whitespace character.
            following_at = end
            while following_at < length and text[following_at].isspace():
                following_at += 1
            if following_at >= length:
                close(end)
                start = end
                index = end
                continue

            following = text[following_at]
            starts_new_sentence = (
                following.isupper()
                or following.isdigit()
                or following == TECH_FILLER  # masked technical text
                or following in "\"'“‘([{-*_#~"
            )
            if starts_new_sentence:
                close(end)
                start = end
            index = end
            continue

        index += 1

    close(length)
    return ranges


def split_sentences(text: str) -> list[str]:
    """Split *text* into prepared, cleaned sentences.

    This convenience wrapper applies the same Markdown and technical
    text handling as the main checker.
    """
    prepared = prepare_text(text)
    return [
        " ".join(prepared.display[start:end].split())
        for start, end in prepared.ranges
    ]


# Preparation and scoring -------------------------------------------------


def _technical_counts(
    ranges: list[tuple[int, int]], spans: list[TechnicalSpan]
) -> list[int]:
    """Attribute each technical span to the sentence containing it."""
    counts = [0] * len(ranges)
    if not ranges:
        return counts
    starts = [start for start, _ in ranges]
    for span in spans:
        position = bisect.bisect_right(starts, span.start) - 1
        if position < 0:
            continue
        start, end = ranges[position]
        if start <= span.start < end:
            counts[position] += 1
    return counts


def prepare_text(text: str) -> PreparedText:
    """Mask technical text and compute sentence ranges for *text*."""
    spans = find_technical_spans(text)
    display, boundaries = _prepare_markdown(text, spans)
    masked = _mask_technical_text(display, spans)
    ranges = split_sentence_ranges(masked, boundaries)
    return PreparedText(
        display=display,
        masked=masked,
        ranges=ranges,
        technical_counts=_technical_counts(ranges, spans),
    )


def analyse_sentence(
    sentence: str,
    ignored: set[str],
    *,
    masked_sentence: str | None = None,
    technical_count: int = 0,
) -> SentenceResult | None:
    """Compute the modified (per-sentence) LIX for one sentence.

    *sentence* is the text shown in diagnostics.  *masked_sentence*
    is the same span with technical text replaced by filler; words
    are counted from it.  *technical_count* is the number of
    technical spans, each of which counts as one word.
    """
    analysis_text = sentence if masked_sentence is None else masked_sentence
    tokens = TOKEN_RE.findall(analysis_text)
    word_count = len(tokens) + technical_count  # A
    if word_count == 0:
        return None

    # The sentence itself counts as 1 toward B; each colon adds 1.
    period_count = 1 + analysis_text.count(":")  # B

    long_occurrences = [
        token
        for token in tokens
        if _letter_count(token) > 6 and not _is_ignored(token, ignored)
    ]
    long_word_count = len(long_occurrences)  # C

    # De-duplicate for display, keeping the order first seen.
    seen: set[str] = set()
    long_words: list[str] = []
    for token in long_occurrences:
        key = token.lower()
        if key not in seen:
            seen.add(key)
            long_words.append(token)

    lix = word_count / period_count + (long_word_count * 100) / word_count
    return SentenceResult(
        sentence=sentence,
        lix=lix,
        word_count=word_count,
        period_count=period_count,
        long_word_count=long_word_count,
        long_words=long_words,
    )


# Output ------------------------------------------------------------------


def print_instructions(limit: float) -> None:
    limit_text = f"{limit:g}"
    print("Instructions for the chatbot")
    print("----------------------------")
    print(
        f"Goal: Improve the writing by reducing the difficulty of each hard "
        f"sentence below the LIX limit of {limit_text}, by using shorter "
        f"words and shorter sentences."
    )
    print()
    print("Step 1 — Update ~/.writing-ignore first:")
    print(
        "Before editing any text, add proper names and accepted technical "
        "or domain jargon that should not be altered to ~/.writing-ignore, "
        "one term per line and all in lowercase (matching is "
        "case-insensitive), then rerun this script so those terms are "
        "excluded from the long-word count and output. Links, email "
        "addresses, XML/HTML tags, and backtick code are ignored "
        "automatically and do not need to be listed."
    )
    print()
    print("Step 2 — Revise selectively:")
    print(
        "Only rewrite a sentence if doing so improves the writing. Leave a "
        "sentence unchanged if revising it would not make it better — for "
        "example:"
    )
    print("- a simple list (where splitting items apart is worse);")
    print("- a title or heading;")
    print("- a direct quotation;")
    print("- necessary technical terminology;")
    print(
        "- a proper name, formula, code identifier, URL, citation, or heading "
        "that cannot be shortened without changing its meaning;"
    )
    print(
        "- wording where a shorter alternative would be inaccurate, "
        "awkward, or would change the meaning or tone."
    )
    print()
    print("Step 3 — Rerun and verify:")
    print(
        "Rerun this script to check for any remaining sentences above the "
        "limit. The task is considered successful if no sentences exceed "
        "the limit, or if there is a clear rationale for leaving each "
        "remaining flagged sentence unchanged."
    )
    print()


def _format_score(value: float) -> str:
    """Format a score with enough precision to show it exceeds a limit.

    Two decimal places (trailing zero trimmed) avoids a score such
    as 40.02 being displayed as "40.0" next to a limit of 40.
    """
    text = f"{value:.2f}"
    if text.endswith("0"):
        text = text[:-1]
    return text


def print_diagnostics(results: list[SentenceResult], limit: float) -> None:
    print("Diagnostic results")
    print("------------------")
    flagged = [result for result in results if result.lix > limit]
    limit_text = f"{limit:g}"
    print(
        f"Checked {len(results)} sentence(s) against the LIX limit of "
        f"{limit_text}; {len(flagged)} exceed it."
    )
    print()

    if not flagged:
        print(
            f"Success: No sentences exceed the LIX limit of {limit_text}. "
            "All sentences are at or below the limit."
        )
        return

    for result in flagged:
        print(
            f"LIX {_format_score(result.lix)} "
            f"(A={result.word_count}, B={result.period_count}, "
            f"C={result.long_word_count}): {result.sentence}"
        )
        if result.long_words:
            for word in result.long_words:
                print(f"- {word}")
        else:
            print(
                "- (no long words; the sentence length alone exceeds the "
                "limit)"
            )
        print()


# Input -------------------------------------------------------------------


def _csv_segments(path: Path) -> list[str]:
    """Extract text segments from a CSV file.

    Prefers an ``Excerpt`` column (the CLEAR corpus format), then
    other obvious text columns; otherwise joins each row's cells.
    """
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            return []
        columns = {
            (name or "").strip().lower(): name for name in reader.fieldnames
        }
        text_column = None
        for preferred in ("excerpt", "text", "content", "passage", "sentence"):
            if preferred in columns:
                text_column = columns[preferred]
                break

        segments: list[str] = []
        for row in reader:
            if text_column is not None:
                value = row.get(text_column) or ""
            else:
                value = " ".join(
                    (cell or "").strip() for cell in row.values() if cell
                )
            if value.strip():
                segments.append(value)
        return segments


def read_segments(path: Path) -> list[str]:
    if path.suffix.lower() == ".csv":
        return _csv_segments(path)
    return [path.read_text(encoding="utf-8", errors="replace")]


def collect_results(
    paths: list[str],
    ignored: set[str],
    extra_texts: list[str] | None = None,
) -> list[SentenceResult]:
    segments: list[str] = list(extra_texts or [])
    stdin_text: str | None = None
    for raw_path in paths:
        if raw_path == "-":
            if stdin_text is None:
                stdin_text = sys.stdin.read()
            segments.append(stdin_text)
        else:
            segments.extend(read_segments(Path(raw_path)))

    results: list[SentenceResult] = []
    for segment in segments:
        prepared = prepare_text(segment)
        for (start, end), technical_count in zip(
            prepared.ranges, prepared.technical_counts
        ):
            masked_sentence = prepared.masked[start:end]
            # Skip blocks made only of technical text (a lone URL or a
            # standalone code fence is not a prose sentence).
            if not TOKEN_RE.search(masked_sentence):
                continue
            sentence = " ".join(prepared.display[start:end].split())
            if not sentence:
                continue
            result = analyse_sentence(
                sentence,
                ignored,
                masked_sentence=masked_sentence,
                technical_count=technical_count,
            )
            if result is not None:
                results.append(result)
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Check per-sentence readability using a modified LIX test "
            "and print instructions plus diagnostics for simplifying "
            "hard sentences."
        )
    )
    parser.add_argument(
        "--limit",
        type=float,
        default=40.0,
        help="maximum allowed LIX score per sentence (default: 40)",
    )
    parser.add_argument(
        "--text",
        action="append",
        default=[],
        metavar="TEXT",
        help="check this literal text (can be repeated)",
    )
    parser.add_argument(
        "--ignore-file",
        type=Path,
        default=None,
        metavar="PATH",
        help="ignore-list file (default: ~/.writing-ignore)",
    )
    parser.add_argument(
        "paths",
        nargs="*",
        metavar="FILE",
        help=(
            "text or CSV file(s) to check; '-' or no file reads "
            "standard input"
        ),
    )
    args = parser.parse_args(argv)

    if args.limit <= 0:
        parser.error("--limit must be a positive number")

    if not args.paths and not args.text and sys.stdin.isatty():
        parser.error(
            "no input given: pass a text/CSV file or pipe text on stdin"
        )
    paths = args.paths or ([] if args.text else ["-"])

    ignored = load_ignore_words(args.ignore_file)
    try:
        results = collect_results(paths, ignored, extra_texts=args.text)
    except OSError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2

    print_instructions(args.limit)
    print_diagnostics(results, args.limit)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except BrokenPipeError:
        # Output was cut short (e.g. piped to `head`); exit quietly.
        devnull = open("/dev/null", "w", encoding="utf-8")
        sys.stdout.flush()
        import os

        os.dup2(devnull.fileno(), sys.stdout.fileno())
        raise SystemExit(0)
