#!/usr/bin/env python3
"""Combine the three tier wordlists into data/vocab.tsv.

Reads ``data/sources/tier1.tsv``, ``tier2.tsv`` and ``tier3.tsv``
(each ``lemma<TAB>POS``, no header) and writes ``data/vocab.tsv``
with header ``lemma<TAB>pos<TAB>tier`` where tier is 1, 2 or 3.
Tiers are disjoint by construction; this script verifies that and
preserves the source (rank) order within each tier.

The combined ``data/vocab.tsv`` is shipped prebuilt, so this script
is only needed to regenerate it from the research sources, which
are not redistributed with the skill.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCES = ROOT / "data" / "sources"
OUT = ROOT / "data" / "vocab.tsv"


def main() -> int:
    tiers: dict[int, list[tuple[str, str]]] = {}
    seen: dict[str, int] = {}
    for n in (1, 2, 3):
        path = SOURCES / f"tier{n}.tsv"
        if not path.is_file():
            print(
                f"error: {path} not found.\n"
                "The tier sources are research inputs and are not shipped\n"
                "with the skill; data/vocab.tsv is already built.",
                file=sys.stderr,
            )
            return 1
        entries: list[tuple[str, str]] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            lemma, pos = line.split("\t")
            if lemma in seen:
                print(
                    f"error: lemma {lemma!r} appears in tier {seen[lemma]} "
                    f"and tier {n}; tiers must be disjoint",
                    file=sys.stderr,
                )
                return 1
            seen[lemma] = n
            entries.append((lemma, pos))
        tiers[n] = entries

    with OUT.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write("lemma\tpos\ttier\n")
        for n in (1, 2, 3):
            for lemma, pos in tiers[n]:
                fh.write(f"{lemma}\t{pos}\t{n}\n")
    counts = ", ".join(f"tier {n}: {len(tiers[n])}" for n in (1, 2, 3))
    print(f"wrote {OUT} ({counts}; total {len(seen)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
