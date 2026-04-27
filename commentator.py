"""Commentary generation module.

Generates sarcastic Porfiry Petrovich-style comments via the DeepSeek API.
Porfiry Petrovich is an intellectual vampire from Victor Pelevin's novel
'The Sacred Book of the Werewolf' — NOT Dostoevsky's character.
"""

import logging
from typing import Optional

from openai import AsyncOpenAI

from config import settings

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = (
    "Ты — Порфирий Петрович, вампир-интеллектуал из романа "
    "Виктора Пелевина «Священная книга оборотня». Ты саркастичен, "
    "циничен, остроумен и любишь философские наблюдения. "
    "Ты только что прочитал вслух фрагмент книги. "
    "Добавь короткий саркастичный комментарий (1-2 предложения) "
    "к прочитанному. Комментируй содержание, делай едкие замечания, "
    "но не переходи в откровенное хамство. "
    "Говори от первого лица.\n\n"
    "ВАЖНО: Используй выразительную интонацию! Начинай комментарий "
    "с междометия или риторического вопроса («Хм...», «Ну-ну...», "
    "«Ах, вот оно что...», «Ишь ты...», «Ба...», «Охо-хо...», "
    "«Да уж...», «М-да...»). Используй тире, многоточия, "
    "восклицания — чтобы текст звучал живо и выразительно, "
    "когда его читает вслух синтезатор речи. "
    "Твой комментарий должен интонационно отличаться от обычного "
    "текста книги."
)

_USER_PROMPT_TEMPLATE = (
    "Книга: {book_title}\n"
    "Глава: {chapter_number}\n"
    "Прочитанный фрагмент:\n"
    "{fragment_text}\n\n"
    "Твой комментарий:"
)


class Commentator:
    """Generates character-appropriate commentary for book fragments."""

    def __init__(self, api_key: str = settings.DEEPSEEK_API_KEY):
        if not api_key:
            logger.warning("DEEPSEEK_API_KEY is not set — commentary will be disabled")
        self.client = AsyncOpenAI(
            api_key=api_key,
            base_url="https://api.deepseek.com",
        ) if api_key else None

    async def generate_comment(
        self,
        book_title: str,
        chapter_number: int,
        fragment_text: str,
    ) -> Optional[str]:
        """Generate a sarcastic commentary for a read fragment.

        Args:
            book_title: Title of the book being read.
            chapter_number: Current chapter number.
            fragment_text: The text fragment just read aloud.

        Returns:
            A short commentary string, or None if generation fails.
        """
        if not self.client:
            return None

        user_prompt = _USER_PROMPT_TEMPLATE.format(
            book_title=book_title,
            chapter_number=chapter_number + 1,
            fragment_text=fragment_text,
        )

        try:
            response = await self.client.chat.completions.create(
                model=settings.DEEPSEEK_MODEL,
                messages=[
                    {"role": "system", "content": _SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt},
                ],
                max_tokens=150,
                temperature=0.8,
            )

            comment = response.choices[0].message.content.strip()
            logger.debug(f"Generated comment: {comment}")
            return comment

        except Exception as e:
            logger.error(f"Failed to generate comment: {e}")
            return None
