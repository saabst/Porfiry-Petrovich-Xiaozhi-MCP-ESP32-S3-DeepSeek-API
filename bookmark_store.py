"""Bookmark persistence module.

Saves and loads reading progress (bookmarks) as JSON.
Each bookmark stores the current chapter, sentence cursor position,
and the timestamp of the last update.
"""

import json
import os
from datetime import datetime, timezone
from typing import Optional

from config import settings


class BookmarkStore:
    """Manages reading bookmarks persisted to a JSON file."""

    def __init__(self, filepath: str = settings.BOOKMARKS_FILE):
        self.filepath = filepath
        self._ensure_output_dir()

    def _ensure_output_dir(self) -> None:
        """Create the output directory if it doesn't exist."""
        directory = os.path.dirname(self.filepath)
        if directory and not os.path.exists(directory):
            os.makedirs(directory, exist_ok=True)

    def _load_all(self) -> dict:
        """Load all bookmarks from the JSON file."""
        if not os.path.exists(self.filepath):
            return {}
        try:
            with open(self.filepath, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            return {}

    def _save_all(self, bookmarks: dict) -> None:
        """Persist all bookmarks to the JSON file."""
        with open(self.filepath, "w", encoding="utf-8") as f:
            json.dump(bookmarks, f, ensure_ascii=False, indent=2)

    def save(self, book_file: str, chapter: int, cursor: int) -> None:
        """Save a bookmark for the given book.

        Args:
            book_file: Filename of the book (e.g. 'crime_and_punishment.fb2').
            chapter: Current chapter number (0-based).
            cursor: Current sentence index within the chapter.
        """
        bookmarks = self._load_all()
        bookmarks[book_file] = {
            "chapter": chapter,
            "cursor": cursor,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        self._save_all(bookmarks)

    def load(self, book_file: str) -> Optional[dict]:
        """Load the bookmark for a given book.

        Returns:
            dict with keys 'chapter', 'cursor', 'updated_at', or None if not found.
        """
        bookmarks = self._load_all()
        return bookmarks.get(book_file)

    def remove(self, book_file: str) -> None:
        """Remove the bookmark for a given book."""
        bookmarks = self._load_all()
        bookmarks.pop(book_file, None)
        self._save_all(bookmarks)

    def list_all(self) -> dict:
        """Return all bookmarks."""
        return self._load_all()
