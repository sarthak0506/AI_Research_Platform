"""Text extraction from fetched bodies, and offset-preserving chunking (plan T3.4).

Input is untrusted. ``extract_text`` is CPU-bound and synchronous: call it via
``asyncio.to_thread``. Text is normalised for storage: NUL and other control characters (which
Postgres ``text`` rejects or which hide content) and bidi override/isolate characters are
removed, line endings become ``\\n`` and runs of blank lines collapse to one.
"""

import codecs
import copy
import io
import math
import re
from bisect import bisect_left
from dataclasses import dataclass
from typing import Any

import structlog
import trafilatura
from pypdf import PdfReader

log = structlog.get_logger(__name__)

MIN_TEXT_CHARS = 200  # below this a page is treated as empty / JS-only
MAX_PDF_PAGES = 50
MAX_TEXT_CHARS = 2_000_000
CHARS_PER_TOKEN = 4

# Removed from the HTML tree before text extraction. trafilatura's fallback extractors can
# otherwise return nav text on link-heavy pages; hidden elements are a prompt-injection vector.
_LOWER_NO_SPACE = "translate(@style, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ ', 'abcdefghijklmnopqrstuvwxyz')"
_STRIPPED_XPATH = (
    "//script | //style | //noscript | //template | //nav | //iframe | //object | //embed"
    " | //svg | //canvas | //*[@role='navigation'] | //*[@hidden]"
    f" | //*[contains({_LOWER_NO_SPACE}, 'display:none')]"
    f" | //*[contains({_LOWER_NO_SPACE}, 'visibility:hidden')]"
)
_HTML_TYPES = frozenset({"text/html", "application/xhtml+xml"})
_UNWANTED_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f‪-‮⁦-⁩]")
_BLANK_LINES = re.compile(r"\n[ \t]*(?:\n[ \t]*)+")
_SENTENCE_END = re.compile(r"[.!?\u3002\uff01\uff1f](?=\s|$)")  # incl. CJK full stop, ! and ?


@dataclass(frozen=True)
class ExtractedDoc:
    """Extracted main text plus metadata.

    ``quality`` is a 0-1 page-quality heuristic (feeds credibility ``page_quality`` in P4):
    ``0.4 * length + 0.3 * prose + 0.1 * has_title + 0.1 * has_date + 0.1 * has_author`` where
    ``length = min(1, chars / 3000)`` (a full article versus a stub) and
    ``prose = min(1, 20 * sentence_ends / words)`` (running prose has roughly one sentence end
    per 20 words; listings, link farms and SEO pages have far fewer).
    """

    text: str
    title: str | None
    published_at: str | None
    authors: list[str]
    language: str | None
    quality: float


def extract_text(body: bytes, content_type: str, url: str | None = None) -> ExtractedDoc | None:
    """Main text of an HTML, PDF or plain-text body; None when empty, JS-only or unreadable.

    HTML: trafilatura (metadata on, comments off, tables kept as text) on a tree with script,
    style, nav and hidden elements removed. PDF: pypdf, first ``MAX_PDF_PAGES`` pages; title,
    author, creation date and ``/Lang`` from the document. Plain text: decoded with its charset.
    """
    media_type, _, params = content_type.partition(";")
    media_type = media_type.strip().lower()
    try:
        if media_type in _HTML_TYPES:
            doc = _extract_html(body, url)
        elif media_type == "application/pdf":
            doc = _extract_pdf(body)
        elif media_type == "text/plain":
            doc = _Raw(text=_decode_text(body, params))
        else:
            return None
    except Exception as exc:  # malformed untrusted input: no document, never a crash
        log.warning("extract_failed", media_type=media_type, error=type(exc).__name__)
        return None
    if doc is None:
        return None
    text = _clean(doc.text)
    if len(text) < MIN_TEXT_CHARS:
        return None
    title = _clean_field(doc.title)
    published_at = _clean_field(doc.published_at)
    authors = _split_authors(doc.authors)
    return ExtractedDoc(
        text=text,
        title=title,
        published_at=published_at,
        authors=authors,
        language=_clean_field(doc.language),
        quality=_quality(text, title, published_at, authors),
    )


@dataclass
class _Raw:
    text: str
    title: str | None = None
    published_at: str | None = None
    authors: str | None = None
    language: str | None = None


def _extract_html(body: bytes, url: str | None) -> _Raw | None:
    tree = trafilatura.load_html(body)
    if tree is None:
        return None
    text_tree = copy.deepcopy(tree)
    for element in text_tree.xpath(_STRIPPED_XPATH):
        if element.getparent() is not None:
            element.drop_tree()  # keeps the element's tail text, unlike parent.remove()
    extracted: Any = trafilatura.bare_extraction(
        text_tree,
        url=url,
        include_comments=False,
        include_tables=True,
        include_images=False,
        include_links=False,
        include_formatting=False,
        with_metadata=False,
    )
    raw = _Raw(text=getattr(extracted, "text", None) or "")
    try:
        # The untouched tree keeps JSON-LD. No "extensive" date search: it guesses from prose.
        meta = trafilatura.extract_metadata(tree, default_url=url, extensive=False)
    except Exception as exc:  # broken metadata: keep the text
        log.info("html_metadata_unreadable", error=type(exc).__name__)
        return raw
    raw.title, raw.published_at = meta.title, meta.date
    raw.authors, raw.language = meta.author, meta.language
    return raw


def _extract_pdf(body: bytes) -> _Raw | None:
    reader = PdfReader(io.BytesIO(body), strict=False)
    if reader.is_encrypted and not reader.decrypt(""):
        return None
    pages: list[str] = []
    total = 0
    for index, page in enumerate(reader.pages):
        if index >= MAX_PDF_PAGES or total >= MAX_TEXT_CHARS:
            break
        try:
            page_text = page.extract_text() or ""
        except Exception as exc:  # one broken page does not sink the document
            log.info("pdf_page_unreadable", page=index, error=type(exc).__name__)
            continue
        pages.append(page_text)
        total += len(page_text)
    raw = _Raw(text="\n\n".join(pages))
    try:
        meta = reader.metadata
        if meta is not None:
            raw.title = meta.title
            raw.authors = meta.author
            created = meta.creation_date
            raw.published_at = created.date().isoformat() if created else None
        lang = reader.root_object.get("/Lang")
        raw.language = str(lang) if lang else None
    except Exception as exc:  # broken metadata: keep the text
        log.info("pdf_metadata_unreadable", error=type(exc).__name__)
    return raw


def _decode_text(body: bytes, params: str) -> str:
    charset = "utf-8"
    for param in params.split(";"):
        name, _, value = param.partition("=")
        if name.strip().lower() == "charset" and value.strip():
            charset = value.strip().strip("\"'")
    data = body[: MAX_TEXT_CHARS * 4]
    try:
        if codecs.lookup(charset).name == "utf-8":
            charset = "utf-8-sig"  # drop a BOM
        return data.decode(charset, errors="replace")
    except LookupError:  # unknown charset, or a codec that is not a text encoding
        return data.decode("utf-8-sig", errors="replace")


def _clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _UNWANTED_CHARS.sub("", text[:MAX_TEXT_CHARS])
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    return _BLANK_LINES.sub("\n\n", text).strip()


def _clean_field(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(_UNWANTED_CHARS.sub("", value).split())[:500]
    return cleaned or None


def _split_authors(value: str | None) -> list[str]:
    if not value:
        return []
    names = (_clean_field(name) for name in value.split(";"))
    return list(dict.fromkeys(name for name in names if name))


def _quality(text: str, title: str | None, published_at: str | None, authors: list[str]) -> float:
    words = len(text.split())
    length = min(1.0, len(text) / 3000)
    prose = min(1.0, 20 * len(_SENTENCE_END.findall(text)) / max(words, 1))
    score = 0.4 * length + 0.3 * prose
    score += 0.1 * (title is not None) + 0.1 * (published_at is not None) + 0.1 * bool(authors)
    return round(min(1.0, score), 3)


# --- chunking ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class TextChunk:
    ordinal: int
    text: str
    token_count: int
    char_start: int
    char_end: int


# Split levels, strongest first: paragraph, sentence, line, word; level 4 is a hard cut.
_SEPARATORS = (
    re.compile(r"\n[ \t\f\v]*\n\s*"),
    # after . ! ? or an ellipsis (optionally closed by a quote or bracket); after CJK . ! ?
    re.compile(
        r"(?:(?<=[.!?\u2026])|(?<=[.!?\u2026][\"'\u201d\u2019)\]]))\s+"
        r"|(?<=[\u3002\uff01\uff1f])\s*"
    ),
    re.compile(r"\n\s*"),
    re.compile(r"\s+"),
)
_HARD_CUT = len(_SEPARATORS)


@dataclass(frozen=True)
class _Segment:
    start: int
    end: int
    boundary: int  # level of the separator before this segment (0 = paragraph)


def estimate_tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def chunk_text(text: str, target_tokens: int = 400, overlap_tokens: int = 40) -> list[TextChunk]:
    """Split ``text`` into chunks of about ``target_tokens`` (estimated as chars / 4).

    Pieces are cut at the strongest boundary available: paragraphs, then sentences, then lines,
    then words; a single unbroken run longer than the target is cut hard. Chunks are packed
    greedily, but a chunk ends at an earlier, stronger boundary when that keeps it at least half
    full. Each chunk after the first also starts up to ``overlap_tokens`` back inside the
    previous one, at a sentence start if possible, else a word start. A chunk never exceeds
    ``target_tokens + overlap_tokens`` (estimated). Invariant: for every chunk,
    ``text[c.char_start:c.char_end] == c.text``; chunks never start or end with whitespace.
    """
    if target_tokens < 1 or not 0 <= overlap_tokens < target_tokens:
        raise ValueError("need target_tokens >= 1 and 0 <= overlap_tokens < target_tokens")
    target = target_tokens * CHARS_PER_TOKEN
    overlap = overlap_tokens * CHARS_PER_TOKEN
    segments = _segments(text, target)
    starts = _sentence_and_word_starts(text) if overlap else ([], [])
    chunks: list[TextChunk] = []
    i = 0
    while i < len(segments):
        start = segments[i].start
        if chunks and overlap:
            start = _overlap_start(chunks[-1], segments[i], overlap, target, starts)
        j = i
        while j + 1 < len(segments) and segments[j + 1].end - start <= target:
            j += 1
        cut = j + 1  # first segment of the next chunk
        if cut < len(segments):
            cut = _best_cut(segments, i, cut, start, target)
        end = segments[cut - 1].end
        piece = text[start:end]
        chunks.append(TextChunk(len(chunks), piece, estimate_tokens(piece), start, end))
        i = cut
    return chunks


def _segments(text: str, cap: int) -> list[_Segment]:
    out: list[_Segment] = []

    def visit(start: int, end: int, level: int, boundary: int) -> None:
        start, end = _strip(text, start, end)
        if start >= end:
            return
        if end - start <= cap:
            out.append(_Segment(start, end, boundary))
        elif level == _HARD_CUT:
            for n, cut in enumerate(range(start, end, cap)):
                out.append(_Segment(cut, min(cut + cap, end), boundary if n == 0 else _HARD_CUT))
        else:
            for n, (piece_start, piece_end) in enumerate(_split(text, start, end, level)):
                visit(piece_start, piece_end, level + 1, boundary if n == 0 else level)

    visit(0, len(text), 0, 0)
    return out


def _split(text: str, start: int, end: int, level: int) -> list[tuple[int, int]]:
    pieces: list[tuple[int, int]] = []
    position = start
    for match in _SEPARATORS[level].finditer(text, start, end):
        if match.start() > position:
            pieces.append((position, match.start()))
        position = max(position, match.end())
    if position < end:
        pieces.append((position, end))
    return pieces


def _strip(text: str, start: int, end: int) -> tuple[int, int]:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return start, end


def _best_cut(segments: list[_Segment], first: int, natural: int, start: int, target: int) -> int:
    """Prefer ending the chunk at the strongest boundary that keeps it at least half full."""
    best = natural
    for cut in range(natural - 1, first, -1):
        if segments[cut - 1].end - start < target // 2:
            break
        if segments[cut].boundary < segments[best].boundary:
            best = cut
    return best


def _sentence_and_word_starts(text: str) -> tuple[list[int], list[int]]:
    sentence_starts = sorted(
        {m.end() for level in (0, 1, 2) for m in _SEPARATORS[level].finditer(text)}
    )
    word_starts = [m.end() for m in _SEPARATORS[3].finditer(text)]
    return sentence_starts, word_starts


def _overlap_start(
    previous: TextChunk,
    first: _Segment,
    overlap: int,
    target: int,
    starts: tuple[list[int], list[int]],
) -> int:
    low = max(previous.char_start + 1, previous.char_end - overlap)
    for candidates in starts:
        k = bisect_left(candidates, low)
        if k < len(candidates) and candidates[k] < previous.char_end:
            if first.end - candidates[k] <= target + overlap:
                return candidates[k]
            break
    return first.start
