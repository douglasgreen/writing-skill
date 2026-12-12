#!/usr/bin/env python3
"""Sentence-level readability checker for prose/Markdown files.

Prints a report with three sections: how to apply the suggestions,
overall readability statistics, and the sentences worth reviewing
(each followed by bulleted, voluntary suggestions). Sentences with
no issues are not printed.

Classic grade formulas (Automated Readability Index, Coleman-Liau,
Flesch-Kincaid, Gunning Fog, SMOG, Linsear Write, FORCAST) and
Flesch Reading Ease are computed here in pure Python. Dale-Chall
and Spache are deliberately not reported: their word lists are not
redistributable. Word familiarity instead uses the tiered lists in
``data/vocab.tsv`` (tier 1 = core 3,000 lemmas, tier 2 = next
2,000, tier 3 = reference tail) plus ``data/replacements.tsv``
(jargon -> plain-English suggestions).

If spaCy with the ``en_core_web_sm`` model is available it is used
for sentence splitting, POS tagging and lemmatisation; otherwise a
stdlib fallback splitter/lemmatiser is used (POS restriction,
passive-voice and procedural-sentence checks are then skipped).

Words that are correct in context should be added to the ignore
list (default ``~/.writing-ignore.csv``; see ``--add-ignore``) so
they are not reported again.

Usage: check.py [--target-grade N] [--add-ignore WORD]... FILE...
"""

from __future__ import annotations

import argparse
import csv
import math
import re
import statistics
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_VOCAB = ROOT / "data" / "vocab.tsv"
DEFAULT_REPLACEMENTS = ROOT / "data" / "replacements.tsv"
DEFAULT_IGNORE = Path.home() / ".writing-ignore.csv"
READING_WPM = 200.0
FUNCTION_POS = {"DET", "ADP", "PRON", "CCONJ", "SCONJ", "PART", "INTJ"}
SKIP_POS = {"PROPN", "NUM", "SYM", "X", "PUNCT", "SPACE"}
MAX_WORDS_HARD = 30       # flag outright
MAX_WORDS_SOFT = 25       # flag when also dense / rare-word heavy
MAX_WORDS_PROCEDURAL = 40


# ---------------------------------------------------------------------------
# Syllable counting (port of the heuristic used by the reference Go
# ``readability`` program, so scores stay comparable with it).
# ---------------------------------------------------------------------------

_SYLLABLE_EXCEPTIONS = {
    "aisle": 1, "area": 3, "being": 2, "comfortable": 3, "create": 2,
    "creative": 3, "diamond": 3, "giant": 2, "idea": 3, "lion": 2,
    "poet": 2, "science": 2, "scientist": 3, "scientists": 3,
    "temperature": 4, "vegetable": 3, "wednesday": 2,
}

_ACCENT_FOLD = {}
for _chars, _base in (
    ("àáâãäåā", "a"), ("èéêëē", "e"), ("ìíîïī", "i"),
    ("òóôõöō", "o"), ("ùúûüū", "u"), ("ýÿ", "y"),
):
    for _c in _chars:
        _ACCENT_FOLD[_c] = _base


def _normalized_letters(word: str) -> list[str]:
    out: list[str] = []
    for ch in word.lower():
        if ch == "æ":
            out += ["a", "e"]
            continue
        if ch == "œ":
            out += ["o", "e"]
            continue
        ch = _ACCENT_FOLD.get(ch, ch)
        if ch.isalpha():
            out.append(ch)
    return out


def _is_vowel_byte(ch: str) -> bool:
    return ch in "aeiou"


def _is_vowel_at(letters: list[str], i: int) -> bool:
    r = letters[i]
    if _is_vowel_byte(r):
        return True
    if r != "y":
        return False
    prev_is_vowel = i > 0 and (_is_vowel_byte(letters[i - 1]) or letters[i - 1] == "y")
    next_is_vowel = i + 1 < len(letters) and _is_vowel_byte(letters[i + 1])
    return not prev_is_vowel and not next_is_vowel


def _ends_with_sibilant_es(letters: list[str]) -> bool:
    w = "".join(letters)
    if w.endswith("les"):
        return True
    stem = letters[:-2]
    if not stem:
        return False
    if stem[-1] in "sxz":
        return True
    s = "".join(stem)
    return s.endswith(("ch", "sh")) or w.endswith(("ces", "ges"))


def _count_syllables_in_part(word: str) -> int:
    letters = _normalized_letters(word)
    if not letters:
        return 1 if any(c.isdigit() for c in word) else 0
    joined = "".join(letters)
    if joined in _SYLLABLE_EXCEPTIONS:
        return _SYLLABLE_EXCEPTIONS[joined]
    if len(letters) <= 3:
        return 1
    count = 0
    in_vowel = False
    for i in range(len(letters)):
        v = _is_vowel_at(letters, i)
        if v and not in_vowel:
            count += 1
        in_vowel = v
    if joined.endswith("es") and len(letters) > 4:
        if not _ends_with_sibilant_es(letters) and not _is_vowel_at(letters, len(letters) - 3) and count > 1:
            count -= 1
    elif joined.endswith("ed") and len(letters) > 3:
        if letters[-3] not in "td" and not _is_vowel_byte(letters[-3]) and count > 1:
            count -= 1
    elif joined.endswith("e"):
        consonant_le = (
            len(letters) > 2 and joined.endswith("le")
            and not _is_vowel_byte(letters[-3])
        )
        if not consonant_le and not joined.endswith("ee") and count > 1:
            count -= 1
    return max(count, 1)


def count_syllables(word: str) -> int:
    """Estimated syllable count; hyphenated parts are summed."""
    if "-" in word:
        total = sum(_count_syllables_in_part(p) for p in word.split("-") if p)
        return total if total else _count_syllables_in_part(word)
    return _count_syllables_in_part(word)


# ---------------------------------------------------------------------------
# Data files: tiered vocabulary, replacements, ignore list.
# ---------------------------------------------------------------------------

@dataclass
class Vocab:
    entries: dict[str, tuple[int, frozenset[str]]] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> "Vocab":
        entries: dict[str, tuple[int, frozenset[str]]] = {}
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                parts = line.rstrip("\n").split("\t")
                if len(parts) != 3 or parts[0] == "lemma":
                    continue
                lemma, pos, tier = parts
                entries[lemma] = (int(tier), frozenset(pos.split("|")))
        return cls(entries)

    def lookup(self, word: str, pos: str) -> int | None:
        """Tier of ``word`` if listed, else None.

        POS is treated leniently (see ``_pos_ok``): a lemma listed
        under a different POS still counts as known. The lists were
        built with spaCy's large model while the runtime checker
        uses the small model, and strict POS matching produced
        false "unknown word" flags on ordinary words the small
        model tags differently (e.g. *contain*/*build* as nouns).
        The POS column is retained in the data file for coverage
        reporting and possible stricter reuse.
        """
        hit = self.entries.get(word)
        if hit is None:
            return None
        return hit[0]


def _pos_ok(listed: frozenset[str], tok_pos: str, lemma: str) -> bool:
    if tok_pos in ("X", ""):
        return True
    if tok_pos in FUNCTION_POS:
        return True
    if lemma in ("the", "a", "an") and tok_pos in ("DET", "PRON"):
        return True
    if lemma == "to" and tok_pos in ("ADP", "PART"):
        return True
    if tok_pos == "AUX" and "VERB" in listed:
        return True
    if tok_pos == "VERB" and "AUX" in listed:
        return True
    return tok_pos in listed


@dataclass
class Replacement:
    phrase: str
    suggestion: str
    pattern: re.Pattern


def load_replacements(path: Path) -> list[Replacement]:
    out: list[Replacement] = []
    if not path.is_file():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        if "\t" not in line:
            continue
        phrase, suggestion = line.split("\t", 1)
        phrase = phrase.strip()
        if not phrase:
            continue
        body = re.escape(phrase).replace(r"\ ", r"\s+")
        pat = re.compile(r"(?<![A-Za-z0-9])" + body + r"(?![A-Za-z0-9])", re.IGNORECASE)
        out.append(Replacement(phrase, suggestion.strip(), pat))
    # Longest phrases first so they win over their own sub-phrases.
    out.sort(key=lambda r: -len(r.phrase))
    return out


def load_ignore(path: Path) -> set[str]:
    words: set[str] = set()
    if not path.is_file():
        return words
    with path.open(newline="", encoding="utf-8") as fh:
        for row in csv.reader(fh):
            if not row:
                continue
            cell = row[0].strip().lower()
            if cell and cell != "word":
                words.add(cell)
    return words


def add_to_ignore(path: Path, words: list[str]) -> list[str]:
    existing = load_ignore(path)
    added: list[str] = []
    for w in words:
        w = w.strip().lower()
        if w and w not in existing:
            existing.add(w)
            added.append(w)
    if added:
        path.parent.mkdir(parents=True, exist_ok=True)
        write_header = not path.is_file() or path.stat().st_size == 0
        with path.open("a", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh, lineterminator="\n")
            if write_header:
                writer.writerow(["word"])
            for w in added:
                writer.writerow([w])
    return added


# ---------------------------------------------------------------------------
# Markdown block extraction (prose only; code, tables, frontmatter and
# HTML comments are dropped; headings and list items are own blocks).
# ---------------------------------------------------------------------------

@dataclass
class Block:
    text: str
    start_line: int
    kind: str  # "para" | "heading" | "list"


_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$")
_LIST_RE = re.compile(r"^\s*(?:[-*+•]|\d{1,3}[.)])\s+(.*)$")
_QUOTE_RE = re.compile(r"^\s*>\s?(.*)$")
_FENCE_RE = re.compile(r"^\s*(```|~~~)")


def _clean_inline(s: str) -> str:
    s = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"(\*\*|__)(.*?)\1", r"\2", s)
    s = re.sub(r"\*([^*]+)\*", r"\1", s)
    s = re.sub(r"`([^`]*)`", r"\1", s)
    return s.replace("~~", "").strip()


def extract_blocks(text: str) -> list[Block]:
    lines = text.splitlines()
    blocks: list[Block] = []
    para: list[str] = []
    para_start = 1

    def flush() -> None:
        nonlocal para
        if para:
            joined = _clean_inline("\n".join(para))
            if joined:
                blocks.append(Block(joined, para_start, "para"))
            para = []

    i = 0
    # YAML frontmatter at the very top.
    if lines and lines[0].strip() == "---":
        i = 1
        while i < len(lines) and lines[i].strip() not in ("---", "..."):
            i += 1
        i += 1

    in_fence = False
    in_comment = False
    while i < len(lines):
        lineno = i + 1
        line = lines[i]
        i += 1

        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue

        # Strip HTML comments (possibly multi-line).
        if in_comment or "<!--" in line:
            kept: list[str] = []
            rest = line
            while rest:
                if in_comment:
                    end = rest.find("-->")
                    if end == -1:
                        rest = ""
                    else:
                        rest = rest[end + 3:]
                        in_comment = False
                elif "<!--" in rest:
                    start = rest.find("<!--")
                    kept.append(rest[:start])
                    end = rest.find("-->", start + 4)
                    if end == -1:
                        rest = ""
                        in_comment = True
                    else:
                        rest = rest[end + 3:]
                else:
                    kept.append(rest)
                    rest = ""
            line = "".join(kept)
            if not line.strip():
                continue

        if not line.strip():
            flush()
            continue
        if line.lstrip().startswith("|"):
            flush()
            continue
        m = _HEADING_RE.match(line)
        if m:
            flush()
            cleaned = _clean_inline(m.group(1))
            if cleaned:
                blocks.append(Block(cleaned, lineno, "heading"))
            continue
        m = _LIST_RE.match(line)
        if m:
            flush()
            cleaned = _clean_inline(m.group(1))
            if cleaned:
                blocks.append(Block(cleaned, lineno, "list"))
            continue
        m = _QUOTE_RE.match(line)
        if m:
            line = m.group(1)
        if not para:
            para_start = lineno
        para.append(line)
    flush()
    return blocks


# ---------------------------------------------------------------------------
# Unified token / sentence model for both backends.
# ---------------------------------------------------------------------------

@dataclass
class Tok:
    surface: str
    lemma: str
    pos: str
    syllables: int
    tier: int | None = None      # None = not listed in any tier
    ignored: bool = False
    content: bool = True         # counts in familiarity checks/coverage
    proper_like: bool = False    # capitalised mid-sentence (Go heuristic)

    @property
    def is_word(self) -> bool:
        return any(c.isalpha() or c.isdigit() for c in self.surface)

    @property
    def letters(self) -> int:
        return sum(1 for c in self.surface if c.isalpha())

    @property
    def chars(self) -> int:
        return sum(1 for c in self.surface if c.isalpha() or c.isdigit())


@dataclass
class Sentence:
    text: str
    line: int
    kind: str
    toks: list[Tok]
    passive: bool = False
    procedural: bool = False

    @property
    def word_count(self) -> int:
        return len(self.toks)

    @property
    def syllables(self) -> int:
        return sum(t.syllables for t in self.toks)

    @property
    def fk_grade(self) -> float:
        if not self.toks:
            return 0.0
        return 0.39 * self.word_count + 11.8 * (self.syllables / self.word_count) - 15.59


def _finish_tok(tok: Tok, index_in_sentence: int, vocab: Vocab, ignore: set[str],
                backend: str, tier: int | None) -> Tok:
    tok.tier = tier
    surf_lower = tok.surface.lower().replace("’", "'")
    tok.ignored = tok.lemma in ignore or surf_lower in ignore
    s = tok.surface
    letters = [c for c in s if c.isalpha()]
    all_caps = len(letters) >= 2 and all(c.isupper() for c in letters)
    first_alpha = next((c for c in s if c.isalpha()), "")
    tok.proper_like = (
        index_in_sentence > 0 and first_alpha.isupper()
        and len(letters) > 1 and not all_caps
    )
    if (
        any(c.isdigit() for c in s)
        or all_caps
        or len(letters) == 1
        or (backend == "spacy" and tok.pos in SKIP_POS)
        or (backend == "fallback" and tier is None and tok.proper_like)
    ):
        tok.content = False
    return tok


# --- spaCy backend ----------------------------------------------------------

def _spacy_sentences(blocks: list[Block], vocab: Vocab, ignore: set[str], nlp) -> list[Sentence]:
    out: list[Sentence] = []
    for block in blocks:
        if not block.text.strip():
            continue
        doc = nlp(block.text)
        for sent in doc.sents:
            toks: list[Tok] = []
            idx = 0
            for t in sent:
                if t.is_space or t.is_punct:
                    continue
                if not (t.is_alpha or any(c.isdigit() for c in t.text)):
                    continue
                lemma = t.lemma_.lower().replace("’", "'")
                if lemma.endswith("'s"):
                    lemma = lemma[:-2]
                tier = vocab.lookup(lemma, t.pos_)
                if tier is None:
                    tier = vocab.lookup(t.text.lower().replace("’", "'"), t.pos_)
                tok = Tok(t.text, lemma, t.pos_, count_syllables(t.text))
                toks.append(_finish_tok(tok, idx, vocab, ignore, "spacy", tier))
                idx += 1
            if not toks:
                continue
            line = block.start_line + block.text[: sent.start_char].count("\n")
            passive = any(t.dep_ in ("auxpass", "nsubjpass") for t in sent)
            has_subject = any(t.dep_ in ("nsubj", "nsubjpass", "expl") for t in sent)
            procedural = (
                not has_subject
                and sent.root.pos_ == "VERB"
                and sent.root.tag_.startswith("VB")
            )
            text = " ".join(block.text[sent.start_char: sent.end_char].split())
            out.append(Sentence(text, line, block.kind, toks, passive, procedural))
    return out


# --- stdlib fallback backend ------------------------------------------------

_WORD_RE = re.compile(r"[^\W_]+(?:['’\-][^\W_]+)*", re.UNICODE)

_TITLE_ABBR = {
    "mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "hon", "rev",
    "maj", "gen", "col", "sgt", "capt", "lt", "gov", "sen", "rep", "pres",
}
_OTHER_ABBR = {
    "etc", "fig", "figs", "no", "nos", "vs", "approx", "dept", "govt",
    "inc", "ltd", "corp", "univ", "assn", "bros", "jan", "feb", "mar",
    "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec", "wal",
}
_CLOSING = {'"', "'", "”", "’", ")", "]", "}"}


def _suppressed_period(text: str, i: int) -> bool:
    if i > 0 and i + 1 < len(text) and text[i - 1].isdigit() and text[i + 1].isdigit():
        return True
    start = i
    while start > 0 and text[start - 1].isalnum():
        start -= 1
    prev = text[start:i].lower()
    if not prev:
        return False
    if prev in _TITLE_ABBR:
        return True
    if len(prev) == 1:
        return True
    if prev in _OTHER_ABBR:
        if prev == "etc":
            k = i + 1
            while k < len(text) and text[k].isspace():
                k += 1
            if k < len(text) and text[k].isupper():
                return False
        return True
    return False


def _terminal_end(text: str, i: int) -> tuple[int, bool]:
    r = text[i]
    end = i + 1
    if r == ".":
        while end < len(text) and text[end] == ".":
            end += 1
    elif r in "?":
        while end < len(text) and text[end] in "?!":
            end += 1
    if r == "…" or (r == "." and end - i != 1):
        return end, False
    if r == "." and end - i == 1 and _suppressed_period(text, i):
        return end, False
    j = end
    has_closing = False
    while j < len(text) and text[j] in _CLOSING:
        j += 1
        has_closing = True
    if has_closing:
        return j, True
    k = j
    while k < len(text) and text[k].isspace():
        k += 1
    if k >= len(text):
        return j, True
    nxt = text[k]
    if nxt.isupper() or nxt.isdigit() or nxt in "\"'“‘([{ $":
        return j, True
    return j, False


def _fallback_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    start = 0
    has_word = False
    i = 0
    while i < len(text):
        r = text[i]
        if r in ".?!…":
            end, is_end = _terminal_end(text, i)
            if is_end and has_word:
                spans.append((start, end))
                start = end
                has_word = False
            i = end
            continue
        if r.isalnum():
            has_word = True
        i += 1
    if has_word and text[start:].strip():
        spans.append((start, len(text)))
    return spans


_IRREGULAR = {
    "am": "be", "is": "be", "are": "be", "was": "be", "were": "be",
    "been": "be", "being": "be", "has": "have", "had": "have",
    "does": "do", "did": "do", "done": "do", "went": "go", "gone": "go",
    "ran": "run", "ate": "eat", "eaten": "eat", "drank": "drink",
    "drunk": "drink", "sang": "sing", "sung": "sing", "sat": "sit",
    "stood": "stand", "understood": "understand", "thought": "think",
    "bought": "buy", "brought": "bring", "caught": "catch",
    "taught": "teach", "found": "find", "kept": "keep", "left": "leave",
    "lost": "lose", "made": "make", "paid": "pay", "said": "say",
    "saw": "see", "seen": "see", "sold": "sell", "sent": "send",
    "spent": "spend", "took": "take", "taken": "take", "told": "tell",
    "won": "win", "wore": "wear", "worn": "wear", "wrote": "write",
    "written": "write", "gave": "give", "given": "give",
    "children": "child", "men": "man", "women": "woman", "feet": "foot",
    "teeth": "tooth", "geese": "goose", "mice": "mouse",
    "better": "well", "best": "well", "worse": "bad", "worst": "bad",
    "lives": "life", "wives": "wife", "leaves": "leaf", "wolves": "wolf",
}


def _undouble(stem: str) -> str:
    if len(stem) >= 2 and stem[-1] == stem[-2] and stem[-1] not in "aeiou":
        return stem[:-1]
    return stem


def _lemma_candidates(word: str) -> list[str]:
    cands: list[str] = []
    if word in _IRREGULAR:
        cands.append(_IRREGULAR[word])
    cands.append(word)
    if word.endswith("ies") and len(word) > 3:
        cands.append(word[:-3] + "y")
    if word.endswith("ing") and len(word) > 4:
        stem = word[:-3]
        cands += [stem, stem + "e", _undouble(stem), _undouble(stem) + "e"]
    if word.endswith("ied") and len(word) > 3:
        cands.append(word[:-3] + "y")
    if word.endswith("ed") and len(word) > 3:
        stem = word[:-2]
        cands += [stem, stem + "e", _undouble(stem), _undouble(stem) + "e", word[:-1]]
    if word.endswith("es") and len(word) > 3:
        cands += [word[:-2], word[:-1]]
    if word.endswith("s") and not word.endswith("ss") and len(word) > 2:
        cands.append(word[:-1])
    if word.endswith("ly") and len(word) > 3:
        cands += [word[:-2], word[:-2] + "y", word[:-1]]
    seen: set[str] = set()
    return [c for c in cands if not (c in seen or seen.add(c))]


def _resolve_lemma(surface: str, vocab: Vocab) -> tuple[str, int | None]:
    w = surface.lower().replace("’", "'")
    base = w[:-2] if w.endswith("'s") else w
    for cand in _lemma_candidates(base):
        tier = vocab.lookup(cand, "X")
        if tier is not None:
            return cand, tier
    guess = _IRREGULAR.get(base, base)
    if guess == base:
        if base.endswith("ies") and len(base) > 3:
            guess = base[:-3] + "y"
        elif base.endswith(("ing", "ed")):
            guess = base[:-3] if base.endswith("ing") else base[:-2]
        elif base.endswith("es") and len(base) > 3:
            guess = base[:-1]
        elif base.endswith("s") and not base.endswith("ss"):
            guess = base[:-1]
    return guess, None


def _fallback_sentences(blocks: list[Block], vocab: Vocab, ignore: set[str]) -> list[Sentence]:
    out: list[Sentence] = []
    for block in blocks:
        if not block.text.strip():
            continue
        for start, end in _fallback_spans(block.text):
            chunk = block.text[start:end]
            toks: list[Tok] = []
            idx = 0
            for m in _WORD_RE.finditer(chunk):
                surface = m.group(0)
                lemma, tier = _resolve_lemma(surface, vocab)
                tok = Tok(surface, lemma, "X", count_syllables(surface))
                toks.append(_finish_tok(tok, idx, vocab, ignore, "fallback", tier))
                idx += 1
            if not toks:
                continue
            first = start + (len(chunk) - len(chunk.lstrip()))
            line = block.start_line + block.text[:first].count("\n")
            out.append(Sentence(" ".join(chunk.split()), line, block.kind, toks))
    return out


# ---------------------------------------------------------------------------
# Aggregate counts and classic formulas.
# ---------------------------------------------------------------------------

@dataclass
class Counts:
    words: int = 0
    sentences: int = 0
    blocks: int = 0
    syllables: int = 0
    letters: int = 0
    chars: int = 0
    mono: int = 0
    poly: int = 0
    complex_words: int = 0
    sample100_points: int = 0
    sample100_sentences: int = 0
    sample150_mono: int = 0
    sample150_words: int = 0
    tier_counts: dict = field(default_factory=lambda: {1: 0, 2: 0, 3: 0, None: 0})
    content_words: int = 0


def _is_simple_compound(surface: str) -> bool:
    if "-" not in surface:
        return False
    return all(count_syllables(p) <= 2 for p in surface.split("-") if p)


def compute_counts(sentences: list[Sentence], n_blocks: int) -> Counts:
    c = Counts(sentences=len(sentences), blocks=n_blocks)
    flat: list[tuple[Tok, int]] = []
    for si, sent in enumerate(sentences):
        for ti, tok in enumerate(sent.toks):
            flat.append((tok, si))
            c.words += 1
            c.syllables += tok.syllables
            c.letters += tok.letters
            c.chars += tok.chars
            if tok.syllables == 1:
                c.mono += 1
            if tok.syllables >= 3:
                c.poly += 1
            if tok.syllables >= 3 and not (ti > 0 and tok.proper_like) and not _is_simple_compound(tok.surface):
                c.complex_words += 1
            if tok.content:
                c.content_words += 1
                if tok.ignored:
                    c.tier_counts[1] += 1
                else:
                    c.tier_counts[tok.tier] = c.tier_counts.get(tok.tier, 0) + 1
    for i, (tok, _si) in enumerate(flat):
        if i < 100:
            c.sample100_points += 3 if tok.syllables >= 3 else 1
        if i < 150:
            c.sample150_words += 1
            if tok.syllables == 1:
                c.sample150_mono += 1
    c.sample100_sentences = len({si for _t, si in flat[:100]}) if flat else 0
    return c


def _avg_sent(c: Counts) -> float:
    return c.words / c.sentences if c.sentences else math.nan


def _syl_per_word(c: Counts) -> float:
    return c.syllables / c.words if c.words else math.nan


def score_ari(c: Counts) -> float:
    if not c.words or not c.sentences:
        return math.nan
    return 4.71 * (c.chars / c.words) + 0.5 * _avg_sent(c) - 21.43


def score_coleman_liau(c: Counts) -> float:
    if not c.words or not c.sentences:
        return math.nan
    l = 100 * c.letters / c.words
    s = 100 * c.sentences / c.words
    return 0.0588 * l - 0.296 * s - 15.8


def score_fkgl(c: Counts) -> float:
    if not c.words or not c.sentences:
        return math.nan
    return 0.39 * _avg_sent(c) + 11.8 * _syl_per_word(c) - 15.59


def score_flesch_ease(c: Counts) -> float:
    if not c.words or not c.sentences:
        return math.nan
    return 206.835 - 1.015 * _avg_sent(c) - 84.6 * _syl_per_word(c)


def score_fog(c: Counts) -> float:
    if not c.words or not c.sentences:
        return math.nan
    return 0.4 * (_avg_sent(c) + 100 * c.complex_words / c.words)


def score_smog(c: Counts) -> float:
    if not c.words or not c.sentences:
        return math.nan
    return 1.0430 * math.sqrt(c.poly * 30.0 / c.sentences) + 3.1291


def score_linsear(c: Counts) -> float:
    if not c.words or not c.sentences:
        return math.nan
    if c.sample100_sentences == 0:
        return math.nan
    r = c.sample100_points / c.sample100_sentences
    return r / 2 if r > 20 else r / 2 - 1


def score_forcast(c: Counts) -> float:
    if not c.words:
        return math.nan
    per150 = c.sample150_mono * 150 / c.sample150_words if c.sample150_words else 0.0
    return 20 - per150 / 10


def classic_scores(c: Counts) -> dict[str, float]:
    return {
        "Automated Readability Index": score_ari(c),
        "Coleman-Liau": score_coleman_liau(c),
        "Flesch-Kincaid Grade": score_fkgl(c),
        "Flesch Reading Ease": score_flesch_ease(c),
        "Gunning Fog": score_fog(c),
        "SMOG": score_smog(c),
        "Linsear Write": score_linsear(c),
        "FORCAST": score_forcast(c),
    }


CONSENSUS_KEYS = [
    "Automated Readability Index", "Coleman-Liau", "Flesch-Kincaid Grade",
    "Gunning Fog", "SMOG",
]


# ---------------------------------------------------------------------------
# Per-sentence issue analysis.
# ---------------------------------------------------------------------------

def _find_replacements(sentence_text: str, replacements: list[Replacement],
                       seen_phrases: set[str], ignore_set: set[str]) -> list[Replacement]:
    hits: list[tuple[int, Replacement]] = []
    spans: list[tuple[int, int]] = []
    for rep in replacements:
        key = rep.phrase.lower()
        if key in seen_phrases or key in ignore_set:
            continue
        for m in rep.pattern.finditer(sentence_text):
            if any(m.start() < e and s < m.end() for s, e in spans):
                continue
            spans.append((m.start(), m.end()))
            hits.append((m.start(), rep))
            seen_phrases.add(key)
            break
    hits.sort(key=lambda h: h[0])
    return [rep for _pos, rep in hits]


def _suggestion_for(lemma: str, single_word_repl: dict[str, str]) -> str | None:
    return single_word_repl.get(lemma)


def analyze_sentence(sent: Sentence, target_grade: float,
                     replacements: list[Replacement], seen_phrases: set[str],
                     ignore_set: set[str], single_word_repl: dict[str, str]) -> list[str]:
    """Return bulleted issues for one sentence (empty = no issues)."""
    if sent.word_count < 4 or sent.kind == "heading":
        return []
    content = [t for t in sent.toks if t.content and not t.ignored]
    oov = [t for t in content if t.tier is None]
    oov_hard = [t for t in oov if t.syllables >= 3 or len(t.surface) >= 8]
    tier3_long = [t for t in content if t.tier == 3 and t.syllables >= 3]
    tier2_very_long = [t for t in content if t.tier == 2 and t.syllables >= 4]
    rare_cluster = len(oov) + len(tier3_long) >= 2
    fk = sent.fk_grade

    max_hard = MAX_WORDS_PROCEDURAL if sent.procedural else MAX_WORDS_HARD
    length_hard = sent.word_count > max_hard
    length_soft = (
        MAX_WORDS_SOFT < sent.word_count <= max_hard
        and (fk > target_grade + 2 or rare_cluster)
    )
    rare_trigger = bool(oov_hard) or rare_cluster
    passive_trigger = sent.passive and sent.word_count > 25

    rep_hits = _find_replacements(sent.text, replacements, seen_phrases, ignore_set)

    if not (length_hard or length_soft or rare_trigger or passive_trigger or rep_hits):
        return []

    issues: list[str] = []

    if length_hard or length_soft:
        guide = "splitting it, or removing detail" if length_hard else "consider tightening or splitting it"
        issues.append(
            f"Long sentence ({sent.word_count} words): {guide}. "
            "Most sentences read more easily at about 14-20 words."
        )

    # Hard / uncommon words, listed once each in order of appearance.
    shown: list[tuple[Tok, str]] = []
    seen_surfaces: set[str] = set()

    def _add(tok: Tok, tag: str) -> None:
        if tok.surface.lower() not in seen_surfaces:
            seen_surfaces.add(tok.surface.lower())
            shown.append((tok, tag))

    for t in oov_hard:
        _add(t, "not in the word lists")
    if rare_cluster:
        for t in oov:
            _add(t, "not in the word lists")
    if rare_trigger or length_hard or length_soft or rep_hits:
        for t in tier3_long:
            _add(t, "tier 3 (less common)")
        for t in tier2_very_long:
            _add(t, "tier 2, long")
    if shown:
        parts = []
        for tok, tag in shown:
            piece = f"'{tok.surface}' ({tag}, {tok.syllables} syll.)"
            sugg = _suggestion_for(tok.lemma, single_word_repl)
            if sugg:
                piece += f" — consider: {sugg}"
            parts.append(piece)
        issues.append(
            "Hard or uncommon word(s): " + "; ".join(parts)
            + ". Consider a simpler word, or define the term if it is needed. "
            "If a word is correct in this context, add its lemma to the ignore list "
            "(see instructions above) so it is not reported again."
        )

    for rep in rep_hits:
        if rep.suggestion.lower().startswith("(omit)"):
            issues.append(f"Wording: consider deleting '{rep.phrase}' (plain-language suggestion: {rep.suggestion}).")
        else:
            issues.append(f"Wording: '{rep.phrase}' could be '{rep.suggestion}'.")

    if sent.passive:
        issues.append("Passive voice: consider the active voice if who did it matters to the reader.")

    if fk > target_grade + 4 and sent.word_count >= 20:
        issues.append(
            f"Dense sentence (roughly grade {fk:.1f} for this sentence alone): "
            "simpler words and shorter clauses would help."
        )

    return issues


# ---------------------------------------------------------------------------
# Report rendering.
# ---------------------------------------------------------------------------

def _fmt_reading_time(words: int) -> str:
    total = int(words / READING_WPM * 60)
    return f"{total // 60}m{total % 60:02d}s"


def render_report(path: Path, sentences: list[Sentence], counts: Counts,
                  scores: dict[str, float], backend_label: str,
                  ignore_path: Path, target_grade: float,
                  replacements: list[Replacement]) -> tuple[str, int]:
    lines: list[str] = []
    lines.append(f"READABILITY CHECK: {path}")
    lines.append("=" * 62)
    lines.append("")
    lines.append("HOW TO APPLY THIS REPORT")
    lines.append("- Every suggestion below is voluntary: apply it only if it improves the writing. Preserve meaning and precision; do not delete a precise term just to improve a score, and do not chop sentences into fragments to game the formulas.")
    lines.append("- Only sentences with issues are listed. Sentences not listed need no change for readability.")
    lines.append(f"- The target consensus grade is {target_grade:g} or below (about grade 8-10 suits general readers; raise it with --target-grade for specialist audiences).")
    lines.append(f"- If a flagged word is correct in this context (a name, technical term, or deliberate choice), add its base form to {ignore_path} (one word per line, header 'word') — e.g. `python3 scripts/check.py --add-ignore <word> <file>` — and it will not be reported again. Phrases from the replacement list can be added the same way.")
    lines.append("- After editing, re-run this checker. Stop when the remaining suggestions would not improve the text, even if the grade is still above target.")
    lines.append("")

    lines.append("OVERALL STATISTICS")
    lines.append(f"Words: {counts.words}")
    lines.append(f"Sentences: {counts.sentences}")
    lines.append(f"Paragraphs/blocks: {counts.blocks}")
    lines.append(f"Syllables: {counts.syllables}")
    lines.append(f"Characters (letters+digits): {counts.chars}")
    if counts.sentences:
        lines.append(f"Average sentence length: {counts.words / counts.sentences:.2f} words")
    if counts.words:
        lines.append(f"Average syllables per word: {counts.syllables / counts.words:.2f}")
    lines.append(f"Estimated reading time: {_fmt_reading_time(counts.words)} (at {READING_WPM:g} wpm)")
    lines.append("Scores:")
    for name, val in scores.items():
        suffix = " (0-100, higher is easier)" if name == "Flesch Reading Ease" else ""
        lines.append(f"  {name}: {val:.2f}{suffix}")
    consensus_vals = [scores[k] for k in CONSENSUS_KEYS if not math.isnan(scores[k])]
    if consensus_vals:
        mean = statistics.mean(consensus_vals)
        lines.append(
            f"Classic consensus grade (mean of ARI, Coleman-Liau, Flesch-Kincaid, "
            f"Gunning Fog, SMOG): {mean:.2f} (median {statistics.median(consensus_vals):.2f}, "
            f"range {min(consensus_vals):.2f}-{max(consensus_vals):.2f}, "
            f"std dev {(statistics.stdev(consensus_vals) if len(consensus_vals) > 1 else 0.0):.2f})"
        )
    cw = counts.content_words
    if cw:
        t1 = counts.tier_counts.get(1, 0)
        t2 = counts.tier_counts.get(2, 0)
        t3 = counts.tier_counts.get(3, 0)
        oov = counts.tier_counts.get(None, 0)
        lines.append(
            f"Word familiarity (content words, n={cw}): tier 1 (core) {100 * t1 / cw:.1f}%, "
            f"tier 2 {100 * t2 / cw:.1f}%, tier 3 (less common) {100 * t3 / cw:.1f}%, "
            f"not listed {100 * oov / cw:.1f}%"
        )
        lines.append(
            f"Unfamiliar words (tier 3 + not listed): {100 * (t3 + oov) / cw:.1f}% "
            "(diagnostic only — replaces the Dale-Chall unfamiliar-word check)"
        )
    lines.append("Dale-Chall and Spache scores are not reported: their word lists are not redistributable, so tier coverage above is used instead.")
    if counts.sentences < 30:
        lines.append(f"Note: SMOG is normed on 30-sentence samples; with {counts.sentences} sentences it is a scaled approximation.")
        if counts.words < 100:
            lines.append(f"Note: Linsear Write is defined on a 100-word sample; only {counts.words} words available.")
        if counts.words < 150:
            lines.append(f"Note: FORCAST is defined on a 150-word sample; only {counts.words} words available.")
    if consensus_vals:
        verdict = "at or below" if mean <= target_grade else "above"
        lines.append(f"Verdict: consensus grade {mean:.2f} is {verdict} the target of {target_grade:g}.")
    lines.append(f"Backend: {backend_label}")
    lines.append("")

    # Sentence-level section.
    single_word_repl: dict[str, str] = {}
    for rep in replacements:
        if " " not in rep.phrase:
            single_word_repl.setdefault(rep.phrase.lower(), rep.suggestion)
    ignore_set = load_ignore(ignore_path)
    seen_phrases: set[str] = set()
    flagged: list[tuple[int, Sentence, list[str]]] = []
    for n, sent in enumerate(sentences, start=1):
        issues = analyze_sentence(sent, target_grade, replacements, seen_phrases, ignore_set, single_word_repl)
        if issues:
            flagged.append((n, sent, issues))

    lines.append(f"SENTENCES TO REVIEW ({len(flagged)} of {len(sentences)} sentences have suggestions)")
    if not flagged:
        lines.append("No sentences need changes for readability. Well done — leave the text as it is.")
    else:
        for n, sent, issues in flagged:
            loc = f"line {sent.line}"
            if sent.kind != "para":
                loc += f", {sent.kind}"
            lines.append("")
            lines.append(f"{n}. [{loc}] \"{sent.text}\"")
            for issue in issues:
                lines.append(f"   - {issue}")
    return "\n".join(lines), len(flagged)


# ---------------------------------------------------------------------------
# Main.
# ---------------------------------------------------------------------------

def _load_spacy():
    import spacy  # noqa: PLC0415

    return spacy.load("en_core_web_sm", disable=["ner"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Sentence-level readability check for prose/Markdown files."
    )
    parser.add_argument("files", nargs="+", help="file(s) to check")
    parser.add_argument("--target-grade", type=float, default=10.0,
                        help="target consensus grade (default: 10)")
    parser.add_argument("--ignore-file", type=Path, default=DEFAULT_IGNORE,
                        help=f"ignore-list CSV (default: {DEFAULT_IGNORE})")
    parser.add_argument("--add-ignore", action="append", default=[], metavar="WORD",
                        help="add WORD to the ignore list before checking (repeatable)")
    parser.add_argument("--vocab", type=Path, default=DEFAULT_VOCAB,
                        help=f"tiered vocabulary TSV (default: {DEFAULT_VOCAB})")
    parser.add_argument("--replacements", type=Path, default=DEFAULT_REPLACEMENTS,
                        help=f"replacement list TSV (default: {DEFAULT_REPLACEMENTS})")
    parser.add_argument("--backend", choices=["auto", "spacy", "fallback"], default="auto",
                        help="sentence/POS backend (default: auto = spaCy if available)")
    args = parser.parse_args(argv)

    if args.add_ignore:
        added = add_to_ignore(args.ignore_file, args.add_ignore)
        for w in added:
            print(f"Added '{w}' to {args.ignore_file}", file=sys.stderr)
        if not added:
            print(f"Already in {args.ignore_file}: {', '.join(args.add_ignore)}", file=sys.stderr)

    try:
        vocab = Vocab.load(args.vocab)
    except FileNotFoundError:
        print(f"error: vocabulary file not found: {args.vocab}", file=sys.stderr)
        return 2
    replacements = load_replacements(args.replacements)
    ignore_set = load_ignore(args.ignore_file)

    backend_label = "stdlib fallback (no POS/passive checks)"
    nlp = None
    if args.backend in ("auto", "spacy"):
        try:
            nlp = _load_spacy()
            backend_label = "spaCy en_core_web_sm (parser sentence splitting)"
        except Exception as exc:  # ImportError, missing model, ...
            if args.backend == "spacy":
                print(f"error: spaCy backend requested but unavailable: {exc}", file=sys.stderr)
                return 2
            backend_label = f"stdlib fallback (spaCy unavailable: {exc})"

    exit_code = 0
    for idx, fname in enumerate(args.files):
        path = Path(fname)
        if idx:
            print("\n" + "=" * 62 + "\n")
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            print(f"error: cannot read {path}: {exc}", file=sys.stderr)
            exit_code = 2
            continue
        blocks = extract_blocks(text)
        if nlp is not None:
            sentences = _spacy_sentences(blocks, vocab, ignore_set, nlp)
        else:
            sentences = _fallback_sentences(blocks, vocab, ignore_set)
        counts = compute_counts(sentences, len(blocks))
        if counts.words == 0:
            print(f"No readable words found in {path}.", file=sys.stderr)
            exit_code = 2
            continue
        report, _n = render_report(path, sentences, counts, classic_scores(counts),
                                   backend_label, args.ignore_file,
                                   args.target_grade, replacements)
        print(report)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
