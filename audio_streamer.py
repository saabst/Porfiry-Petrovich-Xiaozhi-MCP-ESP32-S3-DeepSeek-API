"""Audio streaming module.

Manages the reading flow: sentence queue and commentary generation.
The actual TTS is handled by the Xiaozhi device (ESP32-S3) — this
module only manages what text to send next.

The device's LLM calls our MCP tools, and we return text responses
that the device speaks via its own TTS.

Strategy: return ONE sentence at a time. The device calls
get_next_sentence repeatedly to advance through the chapter.
Commentary is inserted as a separate response before the next sentence.
"""

import asyncio
import logging
from typing import Optional

from config import settings
from commentator import Commentator

logger = logging.getLogger(__name__)

# Timeout for commentary API calls — if DeepSeek is slow,
# don't block the reading stream for more than this
_COMMENTARY_TIMEOUT: float = 5.0


class AudioStreamer:
    """Manages the sentence queue and reading flow for book playback.

    The device handles all audio synthesis. This module tracks position,
    inserts commentary at a configurable frequency (every N sentences),
    and returns ONE sentence at a time via get_next_sentence_async.
    """

    def __init__(self, commentator: Optional[Commentator] = None):
        self.commentator = commentator or Commentator()
        self._current_sentence_index: int = 0
        self._sentences: list[str] = []
        self._book_title: str = ""
        self._chapter_number: int = 0
        self._comment_enabled: bool = False
        self._comment_frequency: int = settings.COMMENTARY_FREQUENCY
        self._sentences_since_last_comment: int = 0
        self._pending_commentary: Optional[str] = None

    def configure(
        self,
        sentences: list[str],
        book_title: str = "",
        chapter_number: int = 0,
        comment_enabled: bool = False,
        start_index: int = 0,
    ) -> None:
        """Configure the streamer for a new chapter.

        Args:
            sentences: List of sentences to stream.
            book_title: Title of the book (for commentary context).
            chapter_number: Current chapter number.
            comment_enabled: Whether to insert commentary.
            start_index: Sentence index to start from (for resume).
        """
        self._sentences = sentences
        self._book_title = book_title
        self._chapter_number = chapter_number
        self._comment_enabled = comment_enabled
        self._current_sentence_index = start_index
        self._sentences_since_last_comment = 0
        self._pending_commentary = None

    @property
    def current_index(self) -> int:
        return self._current_sentence_index

    @property
    def is_finished(self) -> bool:
        """Check if we've reached the end of the chapter."""
        return self._current_sentence_index >= len(self._sentences)

    @property
    def comment_enabled(self) -> bool:
        """Whether commentary is currently enabled."""
        return self._comment_enabled

    @comment_enabled.setter
    def comment_enabled(self, value: bool) -> None:
        """Enable or disable commentary."""
        self._comment_enabled = value
        if value:
            # Reset counter when enabling mid-chapter so commentary
            # triggers after the configured number of new sentences
            self._sentences_since_last_comment = 0
        logger.debug(f"💬 Commentary {'enabled' if value else 'disabled'}")

    async def get_next_sentence_async(self) -> Optional[str]:
        """Get the next sentence to speak.

        Returns ONE sentence at a time. If commentary is due,
        returns the commentary first, then the next sentence
        on the subsequent call.

        Returns:
            A single sentence (or commentary), or None when chapter is finished.
        """
        # If we have a pending commentary, return it first
        if self._pending_commentary is not None:
            result = self._pending_commentary
            self._pending_commentary = None
            return result

        if self.is_finished:
            return None

        sentence = self._sentences[self._current_sentence_index]

        # Check if commentary should be inserted BEFORE this sentence
        if (
            self._comment_enabled
            and self._current_sentence_index > 0
            and self._sentences_since_last_comment >= self._comment_frequency
        ):
            self._sentences_since_last_comment = 0
            comment = await self._generate_commentary()
            if comment:
                # Save the current sentence as pending, return commentary now
                self._pending_commentary = sentence
                return comment

        # Normal case: return the current sentence
        self._current_sentence_index += 1
        self._sentences_since_last_comment += 1
        return sentence

    async def _generate_commentary(self) -> Optional[str]:
        """Generate a Porfiry-style commentary for the last few sentences.

        Has a timeout so a slow DeepSeek API call doesn't block reading.
        """
        if not self.commentator:
            return None

        # Get the last few sentences for context
        context_end = self._current_sentence_index
        context_start = max(0, context_end - self._comment_frequency)
        fragment = " ".join(self._sentences[context_start:context_end])

        if not fragment.strip():
            return None

        try:
            comment = await asyncio.wait_for(
                self.commentator.generate_comment(
                    book_title=self._book_title,
                    chapter_number=self._chapter_number,
                    fragment_text=fragment,
                ),
                timeout=_COMMENTARY_TIMEOUT,
            )
        except asyncio.TimeoutError:
            logger.warning("⏱️ Commentary generation timed out — skipping")
            return None

        if comment:
            logger.info(f"💬 Commentary: {comment[:100]}...")
            return comment

        return None

    def get_progress(self) -> dict:
        """Get current reading progress info."""
        return {
            "index": self._current_sentence_index,
            "total": len(self._sentences),
            "percent": round(
                (self._current_sentence_index / max(len(self._sentences), 1)) * 100, 1
            ),
        }
