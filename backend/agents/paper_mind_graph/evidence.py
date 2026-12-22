"""
Paper Mind Graph - Evidence
===========================
Finds quotes in the paper's own text, so that nothing a model says about a
paper enters the graph without words of the paper to back it.
"""

import bisect
import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import List, Optional

from .schema import Chunk

MIN_QUOTE_CHARS = 20   # letters and digits; shorter quotes match by accident
MIN_SIMILARITY = 0.9   # for quotes with small copying slips
ANCHOR = 24            # characters used to find the ends of an inexact quote


def alnum(text: str) -> str:
    """Letters and digits only, lower case: ignores spacing, hyphens, ligatures."""
    return "".join(c for c in unicodedata.normalize("NFKC", text).lower() if c.isalnum())


@dataclass
class Match:
    """A quote located in the paper."""
    text: str              # the paper's own wording, not the model's
    start: int             # character range in SourceIndex.text
    end: int
    page: int
    chunk_ids: List[str]
    section_id: Optional[str]
    similarity: float      # 1.0 = copied exactly


class SourceIndex:
    """The paper's text, searchable without regard to spacing and hyphenation."""

    def __init__(self, chunks: List[Chunk]):
        self.chunks = chunks
        self.starts: List[int] = []
        parts, position = [], 0
        for chunk in chunks:
            self.starts.append(position)
            parts.append(chunk.text)
            position += len(chunk.text) + 2
        self.text = "\n\n".join(parts)

        letters, self._positions = [], []
        for i, char in enumerate(self.text):
            for c in alnum(char):
                letters.append(c)
                self._positions.append(i)
        self._letters = "".join(letters)

    def find(self, quote: str) -> Optional[Match]:
        """Locate a quote; None if the paper does not say it."""
        wanted = alnum(quote)
        if len(wanted) < MIN_QUOTE_CHARS:
            return None
        start = self._letters.find(wanted)
        if start >= 0:
            return self._match(start, start + len(wanted), 1.0)
        return self._find_inexact(wanted)

    def _find_inexact(self, wanted: str) -> Optional[Match]:
        """Accept a quote with slips if both of its ends are in the paper."""
        if len(wanted) < 2 * ANCHOR:
            return None
        first, last = wanted[:ANCHOR], wanted[-ANCHOR:]
        start = self._letters.find(first)
        while start >= 0:
            limit = start + int(len(wanted) * 1.2)
            tail = self._letters.rfind(last, start, limit)
            if tail >= 0:
                end = tail + ANCHOR
                similarity = SequenceMatcher(
                    None, wanted, self._letters[start:end], autojunk=False
                ).ratio()
                if similarity >= MIN_SIMILARITY:
                    return self._match(start, end, round(similarity, 3))
            start = self._letters.find(first, start + 1)
        return None

    def _match(self, first: int, last: int, similarity: float) -> Match:
        start, end = self._positions[first], self._positions[last - 1] + 1
        # Keep a sign or bracket before, and a unit or full stop after
        while start > 0 and self.text[start - 1] in "-−+±~≈<>≤≥([":
            start -= 1
        while end < len(self.text) and self.text[end] in ".%)]":
            end += 1
        first_chunk = bisect.bisect_right(self.starts, start) - 1
        last_chunk = bisect.bisect_right(self.starts, end - 1) - 1
        chunk = self.chunks[first_chunk]
        return Match(
            text=re.sub(r"\s+", " ", self.text[start:end]),
            start=start,
            end=end,
            page=self._page(chunk, start - self.starts[first_chunk]),
            chunk_ids=[c.id for c in self.chunks[first_chunk:last_chunk + 1]],
            section_id=chunk.section_id,
            similarity=similarity,
        )

    @staticmethod
    def _page(chunk: Chunk, offset: int) -> int:
        page = chunk.page_span[0]
        for location in chunk.source_locations:
            if location.char_start is not None and location.char_start <= offset:
                page = location.page
        return page

    def around(self, match: Match, before: int = 0, after: int = 200) -> str:
        """The matched text with some of its surroundings."""
        return self.text[max(0, match.start - before):match.end + after]


def contains_number(text: str, value: str) -> bool:
    """Is this number written in the text, as a whole number and not part of one?"""
    def plain(s: str) -> str:
        s = unicodedata.normalize("NFKC", s).replace("−", "-").replace("–", "-")
        return re.sub(r"(?<=\d)[,\s](?=\d{3}(?!\d))", "", s)

    numbers = re.findall(r"\d+(?:\.\d+)?", plain(value))
    haystack = plain(text)
    return bool(numbers) and all(
        re.search(rf"(?<![\d.]){re.escape(n)}(?!\.?\d)", haystack) for n in numbers
    )
