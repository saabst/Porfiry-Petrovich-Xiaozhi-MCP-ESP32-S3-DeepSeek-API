"""Configuration module for Porfiry Petrovich audiobook assistant.

Loads settings from environment variables with sensible defaults.
Supports Xiaozhi MCP WebSocket protocol (wss://api.xiaozhi.me/mcp/).
"""

import os
from dotenv import load_dotenv

load_dotenv()


class Settings:
    """Application settings loaded from environment variables."""

    # Xiaozhi MCP — WebSocket connection to device
    _raw_token: str = os.getenv("XIAOZHI_MCP_TOKEN", "")

    # If token already contains wss:// — use as-is
    # Otherwise build the standard URL
    if _raw_token.startswith("wss://"):
        XIAOZHI_MCP_WS_URI: str = _raw_token
        XIAOZHI_MCP_TOKEN: str = _raw_token.split("token=")[-1] if "token=" in _raw_token else _raw_token
    else:
        XIAOZHI_MCP_TOKEN: str = _raw_token
        XIAOZHI_MCP_WS_URI: str = f"wss://api.xiaozhi.me/mcp/?token={_raw_token}"

    # DeepSeek API
    DEEPSEEK_API_KEY: str = os.getenv("DEEPSEEK_API_KEY", "")
    DEEPSEEK_MODEL: str = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")

    # Paths
    BOOKS_DIR: str = os.getenv("BOOKS_DIR", "./books")
    BOOKMARKS_FILE: str = os.getenv("BOOKMARKS_FILE", "./output/bookmarks.json")
    LOG_DIR: str = os.getenv("LOG_DIR", "./output")

    # Defaults
    COMMENTARY_ENABLED: bool = os.getenv("COMMENTARY_ENABLED", "true").lower() == "true"
    COMMENTARY_FREQUENCY: int = int(os.getenv("COMMENTARY_FREQUENCY", "4"))  # comment every N sentences
    LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO")

    # Audio / streaming
    PLAYBACK_TIMEOUT: float = 30.0  # max seconds to wait for device playback

    # Reconnection
    RECONNECT_DELAY: int = 5  # seconds between reconnection attempts


settings = Settings()
