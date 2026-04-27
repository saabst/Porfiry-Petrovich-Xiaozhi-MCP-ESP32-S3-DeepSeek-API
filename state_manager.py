"""Finite state machine for Porfiry Petrovich audiobook assistant.

Manages application states (idle, reading, paused) and routes voice commands
to the appropriate handlers. Commands work in any context.

The device's LLM calls our MCP tools, and we return text responses
that the device speaks via its own TTS.

Strategy: return ONE sentence at a time. The device calls
get_next_sentence repeatedly to advance through the book.
"""

import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from config import settings
from book_parser import BookParser, Book
from book_library import BookLibrary
from text_splitter import split_into_sentences
from bookmark_store import BookmarkStore
from audio_streamer import AudioStreamer

logger = logging.getLogger(__name__)


@dataclass
class State:
    """Current application state."""
    activity: str = "idle"           # "idle" | "reading"
    paused: bool = False
    comment_enabled: bool = settings.COMMENTARY_ENABLED
    current_book: str = ""           # filename
    current_chapter: int = 0
    cursor: int = 0                  # position in sentence_queue
    sentence_queue: List[str] = field(default_factory=list)
    _book_data: Optional[Book] = None  # cached parsed book


class StateManager:
    """Finite state machine that processes voice commands and manages state."""

    # Cache of parsed books: filename -> Book
    _book_cache: Dict[str, Book] = {}

    # Cache of split sentences: (filename, chapter_index) -> List[str]
    _sentence_cache: Dict[tuple, List[str]] = {}

    def __init__(self):
        self.state = State()
        self.book_parser = BookParser()
        self.book_library = BookLibrary()
        self.bookmark_store = BookmarkStore()
        self.audio_streamer = AudioStreamer()

    # ─── Command Handlers ────────────────────────────────────────────────

    async def _cmd_read_book(self, book_name: str) -> Optional[str]:
        """Load and start reading a book.

        Behaviour:
        - If the same book is already being read — acknowledges and continues.
        - If the book was previously stopped (state is idle but book data exists) —
          resumes immediately from memory without reloading.
        - If the book has a saved bookmark — resumes from the bookmark position.
        - Otherwise — starts from the beginning.

        Returns the chapter announcement PLUS the first sentence.
        The device then calls get_next_sentence repeatedly to stream
        the rest of the chapter one sentence at a time.
        """
        if not book_name:
            return "Какую книгу прочитать?"

        # Find the book
        book_info = self.book_library.find_book(book_name)
        if not book_info:
            return f"Книга «{book_name}» не найдена в библиотеке."

        filename = book_info["file"]

        # Case 1: already reading this book — just acknowledge
        if (
            self.state.activity == "reading"
            and self.state.current_book == filename
        ):
            logger.info(f"📖 Already reading: {book_info['title']}")
            return f"Уже читаю «{book_info['title']}»."

        # Case 2: book is loaded in memory from a previous stop — just resume
        if (
            self.state._book_data is not None
            and self.state.current_book == filename
            and self.state.activity == "idle"
        ):
            self.state.activity = "reading"
            self.state.paused = False
            logger.info(f"📖 Resuming already loaded book: {self.state._book_data.title}")
            return await self._read_book_response_with_first_sentence(
                f"Продолжаю читать «{self.state._book_data.title}»."
            )

        # Case 3: new book — parse and load
        try:
            if filename in self._book_cache:
                book = self._book_cache[filename]
                logger.info(f"📖 Using cached book: {book.title}")
            else:
                filepath = self.book_library.get_filepath(filename)
                book = self.book_parser.parse(filepath)
                self._book_cache[filename] = book
                logger.info(f"📖 Parsed and cached book: {book.title}")
        except Exception as e:
            logger.error(f"Failed to parse book: {e}")
            return f"Не удалось загрузить книгу «{book_info['title']}»."

        self.state._book_data = book
        self.state.current_book = filename
        self.state.current_chapter = 0
        self.state.cursor = 0
        self.state.activity = "reading"
        self.state.paused = False

        # Check for bookmark
        bookmark = self.bookmark_store.load(filename)
        if bookmark:
            self.state.current_chapter = bookmark["chapter"]
            self.state.cursor = bookmark["cursor"]
            logger.info(f"Resumed from bookmark: chapter {bookmark['chapter']}, cursor {bookmark['cursor']}")

        # Load the chapter into the streamer
        self._load_chapter()

        return await self._read_book_response_with_first_sentence(
            f"Начинаю читать «{book.title}»."
        )

    async def _read_book_response_with_first_sentence(self, prefix: str) -> str:
        """Build the read_book response: prefix + chapter title + first sentence.

        Returns the announcement and first sentence together so the device
        starts speaking immediately. The device then calls get_next_sentence
        repeatedly to get subsequent sentences.
        """
        chapter_title = self._get_chapter_title()
        announcement = f"{prefix} {chapter_title}".strip()

        # Get the first sentence from the streamer
        first_sentence = await self.audio_streamer.get_next_sentence_async()
        if first_sentence:
            self.state.cursor = self.audio_streamer.current_index
            return f"{announcement}. {first_sentence}"

        return announcement

    async def _cmd_pause(self, _args: str = "") -> Optional[str]:
        """Pause reading."""
        if self.state.activity != "reading":
            return None

        self.state.paused = True
        self._save_bookmark()
        return "Чтение приостановлено."

    async def _cmd_resume(self, _args: str = "") -> Optional[str]:
        """Resume reading."""
        if self.state.activity != "reading":
            return None

        if not self.state.paused:
            return "Чтение уже идёт."

        self.state.paused = False
        return "Продолжаю чтение."

    async def _cmd_comment_on(self, _args: str = "") -> Optional[str]:
        """Enable commentary."""
        self.state.comment_enabled = True
        self.audio_streamer.comment_enabled = True  # uses property setter
        return "Комментарии включены."

    async def _cmd_comment_off(self, _args: str = "") -> Optional[str]:
        """Disable commentary."""
        self.state.comment_enabled = False
        self.audio_streamer.comment_enabled = False  # uses property setter
        return "Комментарии выключены."

    async def _cmd_next_chapter(self, _args: str = "") -> Optional[str]:
        """Go to the next chapter."""
        if not self.state._book_data:
            return None

        if self.state.current_chapter + 1 >= len(self.state._book_data.chapters):
            return "Это последняя глава."

        self.state.current_chapter += 1
        self.state.cursor = 0
        self._load_chapter()
        return self._get_chapter_title()

    async def _cmd_prev_chapter(self, _args: str = "") -> Optional[str]:
        """Go to the previous chapter."""
        if not self.state._book_data:
            return None

        if self.state.current_chapter <= 0:
            return "Это первая глава."

        self.state.current_chapter -= 1
        self.state.cursor = 0
        self._load_chapter()
        return self._get_chapter_title()

    async def _cmd_list_books(self, _args: str = "") -> Optional[str]:
        """List all available books."""
        books = self.book_library.list_books()
        if not books:
            return "В библиотеке нет книг."

        titles = [f"«{b['title']}» — {b['author']}" for b in books]
        return "Доступные книги: " + ", ".join(titles)

    async def _cmd_stop(self, _args: str = "") -> Optional[str]:
        """Stop reading and save bookmark.

        Unlike pause, stop saves the bookmark and sets activity to idle,
        but keeps the book data in memory. When the user asks to read
        the same book again, it resumes immediately from where it stopped.
        """
        if self.state.activity != "reading":
            return None

        self._save_bookmark()
        self.state.activity = "idle"
        self.state.paused = False
        # Keep book data in memory so we can resume immediately
        # on the next "read book" command for the same book
        return "Чтение остановлено. Закладка сохранена."

    async def _cmd_start_over(self, _args: str = "") -> Optional[str]:
        """Start the current book from the very beginning (chapter 0, cursor 0).

        Removes the bookmark so next time it starts fresh.
        """
        if not self.state._book_data:
            return "Нет загруженной книги. Сначала скажите «прочитай книгу»."

        # Remove bookmark
        if self.state.current_book:
            self.bookmark_store.remove(self.state.current_book)

        self.state.current_chapter = 0
        self.state.cursor = 0
        self.state.activity = "reading"
        self.state.paused = False
        self._load_chapter()

        chapter_title = self._get_chapter_title()
        return f"Начинаю сначала. «{self.state._book_data.title}». {chapter_title}"

    async def _cmd_go_to_chapter(self, chapter_str: str) -> Optional[str]:
        """Jump to a specific chapter by number (1-based)."""
        if not self.state._book_data:
            return "Нет загруженной книги. Сначала скажите «прочитай книгу»."

        try:
            chapter_num = int(chapter_str) - 1  # Convert to 0-based
        except ValueError:
            return "Назовите номер главы, например «глава 3»."

        if chapter_num < 0 or chapter_num >= len(self.state._book_data.chapters):
            total = len(self.state._book_data.chapters)
            return f"В книге всего {total} глав. Назовите номер от 1 до {total}."

        self.state.current_chapter = chapter_num
        self.state.cursor = 0
        self.state.activity = "reading"
        self.state.paused = False
        self._load_chapter()

        chapter_title = self._get_chapter_title()
        return f"Глава {chapter_num + 1}. {chapter_title}"

    async def _cmd_clear_cache(self, _args: str = "") -> Optional[str]:
        """Clear all caches (book cache and sentence cache)."""
        cache_size = len(self._book_cache) + len(self._sentence_cache)
        self._book_cache.clear()
        self._sentence_cache.clear()
        logger.info(f"🧹 Cleared {cache_size} cached items")
        return "Кэш очищен."

    # ─── Streaming (called by main.py for read_book tool) ────────────────

    async def get_next_sentence(self) -> Optional[str]:
        """Get the next sentence to speak.

        Called by the device LLM repeatedly to advance through the book.
        Returns ONE sentence at a time. Automatically advances through
        chapters when the current one is finished.

        Commentary (if enabled) is returned as a separate response
        before the next sentence.

        Returns:
            A single sentence (or commentary), or None when the book is
            finished or reading was stopped.
        """
        if (
            self.state.activity != "reading"
            or self.state.paused
        ):
            return None

        # Check if current chapter is finished
        if self.audio_streamer.is_finished:
            result = await self._advance_to_next_chapter()
            if result is None:
                return None  # Book finished or stopped
            return result

        # Get the next sentence (or commentary)
        text = await self.audio_streamer.get_next_sentence_async()
        if text is not None:
            self.state.cursor = self.audio_streamer.current_index
            return text

        # Chapter finished — advance
        return await self._advance_to_next_chapter()

    async def _advance_to_next_chapter(self) -> Optional[str]:
        """Advance to the next chapter.

        Silently transitions to the next chapter and returns the
        chapter title prefix. The device then calls get_next_sentence
        again to get the first sentence of the new chapter.

        Returns:
            Chapter title prefix like '[Глава 2. Название]', or None
            when the book is finished or reading was stopped.
        """
        if self.state.activity != "reading":
            return None

        if self.state.current_chapter + 1 >= len(self.state._book_data.chapters):
            # End of book — save final bookmark and stop
            self.state.activity = "idle"
            self._save_bookmark()
            logger.info("📖 Book finished — bookmark saved")
            return None

        # Advance to next chapter
        self.state.current_chapter += 1
        self.state.cursor = 0
        self._load_chapter()
        logger.info(f"📖 Advanced to chapter {self.state.current_chapter + 1}")

        chapter_title = self._get_chapter_title()
        if chapter_title:
            return f"[Глава {self.state.current_chapter + 1}. {chapter_title}]"
        return None

    # ─── Internal ────────────────────────────────────────────────────────

    def _load_chapter(self) -> None:
        """Load the current chapter's sentences into the streamer.

        Uses sentence caching to avoid re-splitting the same chapter
        when navigating back and forth between chapters.
        """
        if not self.state._book_data:
            return

        chapters = self.state._book_data.chapters
        if not chapters or self.state.current_chapter >= len(chapters):
            return

        chapter = chapters[self.state.current_chapter]
        cache_key = (self.state.current_book, self.state.current_chapter)

        # Check sentence cache
        if cache_key in self._sentence_cache:
            sentences = self._sentence_cache[cache_key]
            logger.debug(f"📝 Using cached sentences for chapter {self.state.current_chapter}")
        else:
            sentences = []
            for paragraph in chapter.paragraphs:
                paragraph_sentences = split_into_sentences(paragraph)
                sentences.extend(paragraph_sentences)
            self._sentence_cache[cache_key] = sentences
            logger.debug(f"📝 Split and cached sentences for chapter {self.state.current_chapter}")

        self.state.sentence_queue = sentences

        self.audio_streamer.configure(
            sentences=sentences,
            book_title=self.state._book_data.title,
            chapter_number=self.state.current_chapter,
            comment_enabled=self.state.comment_enabled,
            start_index=self.state.cursor,
        )

    def _get_chapter_title(self) -> str:
        """Get the title of the current chapter."""
        if not self.state._book_data:
            return ""

        chapters = self.state._book_data.chapters
        if chapters and self.state.current_chapter < len(chapters):
            return chapters[self.state.current_chapter].title
        return ""

    def _save_bookmark(self) -> None:
        """Save the current reading position."""
        if self.state.current_book:
            self.bookmark_store.save(
                book_file=self.state.current_book,
                chapter=self.state.current_chapter,
                cursor=self.state.cursor,
            )
