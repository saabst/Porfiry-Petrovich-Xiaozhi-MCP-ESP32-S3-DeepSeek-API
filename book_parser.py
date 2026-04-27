"""Book parsing module.

Extracts text from FB2, EPUB, and TXT files.
Returns a structured Book object with chapters and paragraphs.
"""

import os
import re
from dataclasses import dataclass, field
from typing import List, Optional

from config import settings


@dataclass
class Chapter:
    """A single chapter within a book."""
    number: int
    title: str
    paragraphs: List[str] = field(default_factory=list)


@dataclass
class Book:
    """A parsed book with metadata and chapters."""
    title: str
    author: str
    filepath: str
    chapters: List[Chapter] = field(default_factory=list)


class BookParser:
    """Parses book files in FB2, EPUB, or TXT format."""

    def parse(self, filepath: str) -> Book:
        """Parse a book file and return a Book object.

        Args:
            filepath: Path to the book file.

        Returns:
            A Book instance with parsed content.

        Raises:
            ValueError: If the file format is unsupported.
            FileNotFoundError: If the file does not exist.
        """
        if not os.path.exists(filepath):
            raise FileNotFoundError(f"Book file not found: {filepath}")

        ext = os.path.splitext(filepath)[1].lower()

        if ext == ".fb2":
            return self._parse_fb2(filepath)
        elif ext == ".epub":
            return self._parse_epub(filepath)
        elif ext == ".txt":
            return self._parse_txt(filepath)
        else:
            raise ValueError(f"Unsupported book format: {ext}")

    def _parse_fb2(self, filepath: str) -> Book:
        """Parse an FB2 file using xml.etree.ElementTree (standard library)."""
        import xml.etree.ElementTree as ET

        tree = ET.parse(filepath)
        root = tree.getroot()

        # FB2 namespace
        ns = {"fb": "http://www.gribuser.ru/xml/fictionbook/2.0"}

        # Extract title
        title_elem = root.find(".//fb:title-info/fb:book-title", ns)
        title = title_elem.text if title_elem is not None else os.path.splitext(os.path.basename(filepath))[0]

        # Extract author
        author_parts = []
        for tag in ("fb:first-name", "fb:middle-name", "fb:last-name"):
            elem = root.find(f".//fb:title-info/fb:author/{tag}", ns)
            if elem is not None and elem.text:
                author_parts.append(elem.text)
        author = " ".join(author_parts) if author_parts else "Unknown Author"

        book = Book(title=title, author=author, filepath=filepath)
        chapter_num = 0
        found_first_real_chapter = False

        # Extract sections from body
        for body in root.findall("fb:body", ns):
            for section in body.findall("fb:section", ns):
                # Extract chapter title
                title_elem = section.find("fb:title", ns)
                chapter_title = self._extract_fb2_text(title_elem) if title_elem is not None else ""

                # Skip sections without a real title (title page, dedication, etc.)
                # that appear before the first named chapter
                if not chapter_title and not found_first_real_chapter:
                    continue

                # Mark that we've found at least one section with content
                if chapter_title:
                    found_first_real_chapter = True

                # If section has no title after the first chapter, give it a generic one
                if not chapter_title:
                    chapter_title = f"Chapter {chapter_num + 1}"

                chapter = Chapter(number=chapter_num, title=chapter_title)
                paragraphs = []

                # Extract all paragraphs from the section (recursively)
                for p in section.iter(f"{{{ns['fb']}}}p"):
                    text = self._extract_fb2_text(p)
                    if text and text.strip():
                        paragraphs.append(text.strip())

                # Also check for empty-line elements
                for el in section.iter(f"{{{ns['fb']}}}empty-line"):
                    paragraphs.append("")

                chapter.paragraphs = paragraphs
                if paragraphs:
                    book.chapters.append(chapter)
                    chapter_num += 1

        # If no sections found, treat the whole body as one chapter
        if not book.chapters:
            chapter = Chapter(number=0, title=title)
            paragraphs = []
            for p in root.iter(f"{{{ns['fb']}}}p"):
                text = self._extract_fb2_text(p)
                if text and text.strip():
                    paragraphs.append(text.strip())
            chapter.paragraphs = paragraphs
            book.chapters.append(chapter)

        return book

    def _extract_fb2_text(self, element) -> str:
        """Recursively extract text from an XML element."""
        if element is None:
            return ""
        parts = []
        # Element text before first child
        if element.text:
            parts.append(element.text.strip())
        # Process children recursively
        for child in element:
            child_text = self._extract_fb2_text(child)
            if child_text:
                parts.append(child_text)
            # Tail text after child
            if child.tail and child.tail.strip():
                parts.append(child.tail.strip())
        return " ".join(parts)

    def _parse_epub(self, filepath: str) -> Book:
        """Parse an EPUB file."""
        try:
            import ebooklib
            from ebooklib import epub
        except ImportError:
            raise ImportError("ebooklib is required for EPUB parsing. Install with: pip install ebooklib")

        epub_book = epub.read_epub(filepath)

        # Extract metadata
        title = epub_book.get_metadata("DC", "title")
        title = title[0][0] if title else os.path.splitext(os.path.basename(filepath))[0]

        author = epub_book.get_metadata("DC", "creator")
        author = author[0][0] if author else "Unknown Author"

        book = Book(title=title, author=author, filepath=filepath)
        chapter_num = 0

        for item in epub_book.get_items():
            if item.get_type() == ebooklib.ITEM_DOCUMENT:
                content = item.get_content()
                text = self._extract_epub_text(content)
                if not text.strip():
                    continue

                # Try to extract a title from the content
                chapter_title = self._extract_epub_title(content) or f"Chapter {chapter_num + 1}"

                # Split into paragraphs
                paragraphs = [p.strip() for p in re.split(r'<p[^>]*>|</p>|<div[^>]*>|</div>|<br\s*/?>', text) if p.strip()]

                chapter = Chapter(number=chapter_num, title=chapter_title, paragraphs=paragraphs)
                book.chapters.append(chapter)
                chapter_num += 1

        return book

    def _extract_epub_text(self, content: bytes) -> str:
        """Extract plain text from EPUB HTML content."""
        import html
        text = content.decode("utf-8", errors="replace")
        # Remove scripts and styles
        text = re.sub(r'<script[^>]*>.*?</script>', '', text, flags=re.DOTALL)
        text = re.sub(r'<style[^>]*>.*?</style>', '', text, flags=re.DOTALL)
        # Remove HTML tags
        text = re.sub(r'<[^>]+>', ' ', text)
        # Unescape HTML entities
        text = html.unescape(text)
        # Collapse whitespace
        text = re.sub(r'\s+', ' ', text).strip()
        return text

    def _extract_epub_title(self, content: bytes) -> Optional[str]:
        """Extract the title from EPUB HTML content."""
        text = content.decode("utf-8", errors="replace")
        match = re.search(r'<h[1-3][^>]*>(.*?)</h[1-3]>', text, re.DOTALL)
        if match:
            title = re.sub(r'<[^>]+>', '', match.group(1)).strip()
            return title if title else None
        return None

    def _parse_txt(self, filepath: str) -> Book:
        """Parse a plain text file.

        Chapters are detected by headers (e.g., "Глава 1", "Chapter 1")
        or by double newlines separating sections.
        """
        with open(filepath, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()

        title = os.path.splitext(os.path.basename(filepath))[0]
        book = Book(title=title, author="Unknown Author", filepath=filepath)

        # Try to detect chapter headers
        chapter_pattern = re.compile(
            r'^(?:Глава|Chapter|Часть|Part)\s+[IVXLCDM\d]+[\.\s]*.*?$',
            re.IGNORECASE | re.MULTILINE
        )

        # Split by chapter headers
        parts = chapter_pattern.split(text)
        headers = chapter_pattern.findall(text)

        if len(parts) > 1:
            # First part is before the first chapter (could be title/annotation)
            for i, part in enumerate(parts[1:], 1):
                chapter_title = headers[i - 1].strip() if i - 1 < len(headers) else f"Chapter {i}"
                paragraphs = [p.strip() for p in part.strip().split('\n\n') if p.strip()]
                chapter = Chapter(number=i - 1, title=chapter_title, paragraphs=paragraphs)
                book.chapters.append(chapter)
        else:
            # No chapter headers found — treat as single chapter
            paragraphs = [p.strip() for p in text.strip().split('\n\n') if p.strip()]
            chapter = Chapter(number=0, title=title, paragraphs=paragraphs)
            book.chapters.append(chapter)

        return book
