"""Transcript cleaning, script detection, and grapheme-safe text chunking."""

from __future__ import annotations

import html
import re
import unicodedata

_TELUGU_CHAR_RE = re.compile(r"[\u0C00-\u0C7F]")
_LATIN_LETTER_RE = re.compile(r"[A-Za-z]")

# Zero-width / invisible characters to strip unconditionally (ZWJ/ZWNJ handled separately).
_INVISIBLE_JUNK_RE = re.compile(r"[\ufeff\u200b\u2060\u00ad\u180e\u200e\u200f]")

# ZWJ (\u200d) and ZWNJ (\u200c) are preserved when adjacent to Telugu characters.
_ZW_JOINER_RE = re.compile(r"[\u200c\u200d]")

# Subtitle detection and parsing patterns (SRT & WebVTT).
_TIMESTAMP_LINE_RE = re.compile(
    r"^\s*(?:\d{1,2}:)?\d{2}:\d{2}[.,]\d{3}\s*-->\s*(?:\d{1,2}:)?\d{2}:\d{2}[.,]\d{3}(?:\s+.*)?$"
)
_WEBVTT_HEADER_RE = re.compile(r"^\s*WEBVTT(?:\s.*)?$", re.IGNORECASE)
_VTT_META_LINE_RE = re.compile(r"^(?:Kind|Language)\s*:\s*.*$", re.IGNORECASE)
_VTT_BLOCK_START_RE = re.compile(r"^(?:NOTE|STYLE|REGION)(?:\s.*)?$")
_CUE_NUMBER_RE = re.compile(r"^\s*\d+\s*$")
_SUBTITLE_TAG_RE = re.compile(
    r"<(?:/?[a-zA-Z][a-zA-Z0-9_.:-]*(?:\s+[^<>]*)?|\d{1,2}:\d{2}(?::\d{2})?[.,]\d{3})>"
)

# Sentence splitting: break after sentence punctuation (including Devanagari/Telugu danda । and ॥)
# followed by whitespace, or at single newlines.
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[।॥.!?;])\s+|\n+")
_COMMA_SPLIT_RE = re.compile(r"(?<=[,،、])\s*|\s+")


def _strip_non_telugu_joiners(text: str) -> str:
    """Keep ZWJ/ZWNJ only when adjacent to Telugu script characters."""
    if "\u200c" not in text and "\u200d" not in text:
        return text

    out: list[str] = []
    length = len(text)
    for idx, ch in enumerate(text):
        if ch in ("\u200c", "\u200d"):
            prev_telugu = idx > 0 and "\u0C00" <= text[idx - 1] <= "\u0C7F"
            next_telugu = idx + 1 < length and "\u0C00" <= text[idx + 1] <= "\u0C7F"
            if prev_telugu or next_telugu:
                out.append(ch)
        else:
            out.append(ch)
    return "".join(out)


def _looks_like_subtitles(lines: list[str]) -> bool:
    """Return True when input contains a WEBVTT header or SRT/VTT cue timestamps."""
    for idx, line in enumerate(lines):
        if idx < 5 and _WEBVTT_HEADER_RE.match(line):
            return True
        if _TIMESTAMP_LINE_RE.match(line):
            return True
    return False


def _strip_subtitle_markup(lines: list[str]) -> list[str]:
    """Strip SRT/VTT headers, cue indices, timestamps, and inline tags cleanly."""
    cleaned_lines: list[str] = []
    in_vtt_header = False
    in_vtt_block = False

    total = len(lines)
    for idx, raw_line in enumerate(lines):
        stripped = raw_line.strip()

        if idx == 0 and _WEBVTT_HEADER_RE.match(stripped):
            in_vtt_header = True
            continue

        if in_vtt_header:
            if stripped == "":
                in_vtt_header = False
                continue
            if _VTT_META_LINE_RE.match(stripped) or not _TIMESTAMP_LINE_RE.match(stripped):
                # Skip WebVTT header metadata until first blank line or timestamp.
                continue
            in_vtt_header = False

        if in_vtt_block:
            if stripped == "":
                in_vtt_block = False
            continue

        if _VTT_BLOCK_START_RE.match(stripped):
            in_vtt_block = True
            continue

        if _TIMESTAMP_LINE_RE.match(stripped):
            continue

        # Remove numeric cue index only when directly followed by a timestamp line.
        if _CUE_NUMBER_RE.match(stripped) and idx + 1 < total and _TIMESTAMP_LINE_RE.match(lines[idx + 1]):
            continue

        without_tags = _SUBTITLE_TAG_RE.sub("", raw_line)
        unescaped = html.unescape(without_tags)
        cleaned_lines.append(unescaped)

    return cleaned_lines


def clean_transcript(text: str, strip_subtitles: bool = True) -> str:
    """Normalize line endings, remove junk/subtitles, and preserve Telugu script."""
    if not text:
        return ""

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    normalized = _INVISIBLE_JUNK_RE.sub("", normalized)
    normalized = _strip_non_telugu_joiners(normalized)

    lines = normalized.split("\n")
    if strip_subtitles and _looks_like_subtitles(lines):
        lines = _strip_subtitle_markup(lines)

    trimmed_lines = [re.sub(r"[ \t]+", " ", line).strip() for line in lines]
    rejoined = "\n".join(trimmed_lines)
    rejoined = re.sub(r"\n{3,}", "\n\n", rejoined)
    return rejoined.strip()


def detect_script(text: str) -> str:
    """Detect whether transcript text is 'telugu', 'english', or 'mixed'."""
    if not text:
        return "english"

    telugu_count = len(_TELUGU_CHAR_RE.findall(text))
    latin_count = len(_LATIN_LETTER_RE.findall(text))

    if telugu_count == 0 and latin_count == 0:
        return "english"
    if telugu_count > 0 and latin_count == 0:
        return "telugu"
    if latin_count > 0 and telugu_count == 0:
        return "english"

    total = telugu_count + latin_count
    if (telugu_count / total) >= 0.15 and (latin_count / total) >= 0.15:
        return "mixed"
    return "telugu" if telugu_count >= latin_count else "english"


def _is_combining_or_joiner(ch: str) -> bool:
    """Return True for combining marks or joiners that must stay attached to base char."""
    if ch in ("\u200c", "\u200d"):
        return True
    cat = unicodedata.category(ch)
    return cat.startswith("M")


def _split_long_token(token: str, max_chars: int) -> list[str]:
    """Split an unspaced oversized token on grapheme-cluster boundaries."""
    if len(token) <= max_chars:
        return [token]

    clusters: list[str] = []
    current: list[str] = []
    for idx, ch in enumerate(token):
        if idx > 0 and not _is_combining_or_joiner(ch) and token[idx - 1] != "\u200d" and token[idx - 1] != "\u0C4D":
            clusters.append("".join(current))
            current = [ch]
        else:
            current.append(ch)
    if current:
        clusters.append("".join(current))

    pieces: list[str] = []
    buf = ""
    for cluster in clusters:
        if len(cluster) > max_chars:
            # Degenerate cluster larger than max_chars: flush buffer and emit cluster safely.
            if buf:
                pieces.append(buf)
                buf = ""
            for i in range(0, len(cluster), max_chars):
                pieces.append(cluster[i : i + max_chars])
            continue
        if buf and len(buf) + len(cluster) > max_chars:
            pieces.append(buf)
            buf = cluster
        else:
            buf += cluster
    if buf:
        pieces.append(buf)
    return pieces


def _pack_segments(segments: list[str], separator: str, max_chars: int) -> list[str]:
    """Greedily pack non-empty segments joined by ``separator`` within ``max_chars``."""
    packed: list[str] = []
    current = ""
    sep_len = len(separator)

    for seg in segments:
        seg = seg.strip()
        if not seg:
            continue
        if not current:
            current = seg
        elif len(current) + sep_len + len(seg) <= max_chars:
            current = f"{current}{separator}{seg}"
        else:
            packed.append(current)
            current = seg

    if current:
        packed.append(current)
    return packed


def _split_oversized_paragraph(paragraph: str, max_chars: int) -> list[str]:
    """Split a paragraph exceeding ``max_chars`` by sentences, commas/spaces, then clusters."""
    sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(paragraph) if s.strip()]
    units: list[str] = []

    for sentence in sentences:
        if len(sentence) <= max_chars:
            units.append(sentence)
            continue

        words = [w.strip() for w in _COMMA_SPLIT_RE.split(sentence) if w.strip()]
        expanded_words: list[str] = []
        for word in words:
            if len(word) <= max_chars:
                expanded_words.append(word)
            else:
                expanded_words.extend(_split_long_token(word, max_chars))

        units.extend(_pack_segments(expanded_words, " ", max_chars))

    return _pack_segments(units, " ", max_chars)


def chunk_text(text: str, max_chars: int = 1600) -> list[str]:
    """Split text into TTS-safe chunks <= ``max_chars`` preserving every word and cluster."""
    if max_chars < 1:
        raise ValueError("max_chars must be >= 1")
    if not text or not text.strip():
        return []

    paragraphs = [p.strip() for p in re.split(r"\n{2,}", text.strip()) if p.strip()]
    paragraph_units: list[str] = []

    for para in paragraphs:
        if len(para) <= max_chars:
            paragraph_units.append(para)
        else:
            paragraph_units.extend(_split_oversized_paragraph(para, max_chars))

    return _pack_segments(paragraph_units, "\n\n", max_chars)
