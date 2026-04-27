"""Book library management module.

Scans the books directory and builds an index of available books.
Uses fast metadata scanning to avoid parsing entire books for listing.
"""

import os
import re
from typing import List, Dict, Optional

from config import settings
from book_parser import BookParser


SUPPORTED_EXTENSIONS = {".fb2", ".epub", ".txt"}


class BookLibrary:
    """Manages the collection of books available for reading."""

    def __init__(self, books_dir: str = settings.BOOKS_DIR):
        self.books_dir = books_dir
        self._ensure_books_dir()

    def _ensure_books_dir(self) -> None:
        """Create the books directory if it doesn't exist."""
        if not os.path.exists(self.books_dir):
            os.makedirs(self.books_dir, exist_ok=True)

    def _scan_metadata_fb2(self, filepath: str) -> Optional[Dict[str, str]]:
        """Fast metadata extraction from FB2 — reads only the XML header, not the full book.

        Parses just the <title-info> section using a streaming approach,
        avoiding loading the entire XML tree into memory.
        """
        try:
            import xml.etree.ElementTree as ET
            # Iterparse only processes the document until we find what we need
            # and then we can stop — much faster for large FB2 files
            ns = "http://www.gribuser.ru/xml/fictionbook/2.0"
            ns_map = {"fb": ns}

            title = None
            author_parts = []

            for event, elem in ET.iterparse(filepath, events=("end",)):
                tag = elem.tag
                if tag == f"{{{ns}}}book-title" and title is None:
                    title = elem.text.strip() if elem.text else None
                elif tag == f"{{{ns}}}first-name" and not author_parts:
                    if elem.text:
                        author_parts.append(elem.text.strip())
                elif tag == f"{{{ns}}}middle-name" and not author_parts:
                    if elem.text:
                        author_parts.append(elem.text.strip())
                elif tag == f"{{{ns}}}last-name" and not author_parts:
                    if elem.text:
                        author_parts.append(elem.text.strip())
                elif tag == f"{{{ns}}}title-info":
                    # We've processed the entire title-info block — stop here
                    # Clear the element to free memory
                    elem.clear()
                    break

                # Clear processed elements to free memory
                elem.clear()

            if title is None:
                title = os.path.splitext(os.path.basename(filepath))[0]
            author = " ".join(author_parts) if author_parts else "Unknown Author"

            return {"title": title, "author": author}
        except Exception:
            return None

    def _scan_metadata_epub(self, filepath: str) -> Optional[Dict[str, str]]:
        """Fast metadata extraction from EPUB — reads only the OPF metadata."""
        try:
            import zipfile
            import xml.etree.ElementTree as ET

            with zipfile.ZipFile(filepath, "r") as z:
                # Find the OPF file (container.xml points to it)
                try:
                    container_xml = z.read("META-INF/container.xml")
                    container_root = ET.fromstring(container_xml)
                    # Namespace for container
                    ns_c = "urn:oasis:names:tc:opendocument:xmlns:container"
                    rootfile = container_root.find(f".//{{{ns_c}}}rootfile")
                    if rootfile is not None:
                        opf_path = rootfile.get("full-path", "")
                    else:
                        opf_path = None
                except KeyError:
                    opf_path = None

                if not opf_path:
                    # Fallback: find any .opf file
                    opf_files = [n for n in z.namelist() if n.endswith(".opf")]
                    opf_path = opf_files[0] if opf_files else None

                if opf_path:
                    opf_data = z.read(opf_path)
                    opf_root = ET.fromstring(opf_data)
                    # Dublin Core namespace
                    ns_dc = "http://purl.org/dc/elements/1.1/"
                    title_elem = opf_root.find(f".//{{{ns_dc}}}title")
                    author_elem = opf_root.find(f".//{{{ns_dc}}}creator")
                    title = title_elem.text if title_elem is not None else None
                    author = author_elem.text if author_elem is not None else None
                    return {
                        "title": title or os.path.splitext(os.path.basename(filepath))[0],
                        "author": author or "Unknown Author",
                    }

            return None
        except Exception:
            return None

    def _scan_metadata_txt(self, filepath: str) -> Dict[str, str]:
        """Fast metadata extraction from TXT — just use the filename."""
        return {
            "title": os.path.splitext(os.path.basename(filepath))[0],
            "author": "Unknown Author",
        }

    def _scan_metadata(self, filepath: str) -> Optional[Dict[str, str]]:
        """Extract metadata without full book parsing.

        Uses format-specific fast scanners that only read headers/metadata.
        Returns None if fast scan fails (fall back to full parse).
        """
        ext = os.path.splitext(filepath)[1].lower()
        if ext == ".fb2":
            return self._scan_metadata_fb2(filepath)
        elif ext == ".epub":
            return self._scan_metadata_epub(filepath)
        elif ext == ".txt":
            return self._scan_metadata_txt(filepath)
        return None

    def list_books(self) -> List[Dict[str, str]]:
        """Scan the books directory and return metadata for all available books.

        Uses fast metadata scanning (reads only headers, not full content).
        Falls back to full parsing only if fast scan fails.

        Returns:
            A list of dicts with keys: 'title', 'author', 'file'.
        """
        if not os.path.isdir(self.books_dir):
            return []

        books = []
        parser = BookParser()

        for filename in os.listdir(self.books_dir):
            ext = os.path.splitext(filename)[1].lower()
            if ext not in SUPPORTED_EXTENSIONS:
                continue

            filepath = os.path.join(self.books_dir, filename)
            if not os.path.isfile(filepath):
                continue

            # Try fast metadata scan first
            meta = self._scan_metadata(filepath)
            if meta is not None:
                books.append({
                    "title": meta["title"],
                    "author": meta["author"],
                    "file": filename,
                })
                continue

            # Fallback: full parse (should rarely happen)
            try:
                book = parser.parse(filepath)
                books.append({
                    "title": book.title,
                    "author": book.author,
                    "file": filename,
                })
            except Exception:
                books.append({
                    "title": os.path.splitext(filename)[0],
                    "author": "Unknown",
                    "file": filename,
                })

        return books

    def find_book(self, query: str) -> Dict[str, str]:
        """Find a book by title (case-insensitive partial match).

        Args:
            query: Search query (e.g. "преступление и наказание").

        Returns:
            A dict with 'title', 'author', 'file' keys, or empty dict if not found.
        """
        query_lower = query.lower().strip()
        books = self.list_books()

        # Exact match first
        for book in books:
            if book["title"].lower() == query_lower:
                return book

        # Partial match
        for book in books:
            if query_lower in book["title"].lower():
                return book

        return {}

    def get_filepath(self, filename: str) -> str:
        """Get the full path to a book file."""
        return os.path.join(self.books_dir, filename)
