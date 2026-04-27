"""Smart text splitting module.

Splits paragraphs into sentences with awareness of Russian punctuation,
dialogues, ellipsis, and common abbreviations.
"""

import re
from typing import List


# Patterns that should NOT be treated as sentence boundaries
_NON_BOUNDARY_PATTERNS = [
    # Abbreviations
    r'\b[Тт]\.\s*[еE]\.',   # т.е.
    r'\b[Тт]\.\s*[кK]\.',   # т.к.
    r'\b[Ии]\.\s*[тТ]\.\s*[дД]\.',  # и т.д.
    r'\b[Ии]\.\s*[тТ]\.\s*[пП]\.',  # и т.п.
    r'\b[Дд]\.\s*[оО]\.',   # д.о.
    r'\b[СС]\.\s*[шШ]\.',   # с.ш.
    r'\b[вВ]\.\s*[дД]\.',   # в.д.
    r'\b[гГ]\.',            # г. (год)
    r'\b[стрСтр]\.',        # стр.
    r'\b[смСм]\.',          # см.
    r'\b[тТ]\s*\.\s*[еЕ]\s*\.',  # т. е.
    # Numbers with dots (e.g., "I. Введение", "1. Глава")
    r'^\s*\d+\.\s+',
    r'^\s*[IVXLCDM]+\.\s+',
]

# Compiled non-boundary regex
_NON_BOUNDARY_RE = re.compile('|'.join(_NON_BOUNDARY_PATTERNS), re.UNICODE)

# Sentence-ending punctuation
_SENTENCE_END = re.compile(r'([.!?…]+)(\s+|$)')


def split_into_sentences(text: str) -> List[str]:
    """Split text into a list of sentences.

    Handles Russian punctuation, dialogues, ellipsis, and common abbreviations.
    Processes multi-paragraph text and returns a flat list of sentences.
    No [PAUSE] tokens are inserted — the device's TTS handles natural pacing.

    Args:
        text: Input text (may contain multiple paragraphs separated by \\n\\n).

    Returns:
        Flat list of sentences from all paragraphs.
    """
    if not text or not text.strip():
        return []

    # Split into paragraphs first
    paragraphs = re.split(r'\n\s*\n', text.strip())
    result: List[str] = []

    for paragraph in paragraphs:
        paragraph = paragraph.strip()
        if not paragraph:
            continue

        # Split paragraph into sentences
        sentences = _split_paragraph(paragraph)
        result.extend(sentences)

    return result


def _split_paragraph(paragraph: str) -> List[str]:
    """Split a single paragraph into sentences."""
    sentences: List[str] = []
    current = ""
    i = 0

    while i < len(paragraph):
        char = paragraph[i]

        # Check for sentence-ending punctuation
        match = _SENTENCE_END.match(paragraph, i)
        if match:
            # Tentative end
            candidate = current + match.group(1)
            rest_start = i + len(match.group(0))
            rest = paragraph[rest_start:].strip()

            # Check if this is a false positive (abbreviation, etc.)
            if _is_true_sentence_boundary(candidate, rest):
                sentences.append(candidate.strip())
                current = ""
                i = rest_start
                continue
            else:
                current = candidate
                i += len(match.group(1))
        else:
            current += char
            i += 1

    # Add remaining text
    remaining = current.strip()
    if remaining:
        sentences.append(remaining)

    return sentences


def _is_true_sentence_boundary(candidate: str, rest: str) -> bool:
    """Determine if a punctuation mark is a true sentence boundary.

    Returns False if the punctuation is part of an abbreviation, number,
    or other construct that shouldn't end a sentence.
    """
    # Check if the candidate ends with a non-boundary pattern
    if _NON_BOUNDARY_RE.search(candidate):
        return False

    # If the rest starts with a lowercase letter, it's likely not a boundary
    # (unless it's a dialogue continuation)
    if rest and rest[0].islower() and rest[0] != '—' and rest[0] != '-':
        return False

    # If the rest is empty, it's definitely a boundary
    if not rest:
        return True

    return True
