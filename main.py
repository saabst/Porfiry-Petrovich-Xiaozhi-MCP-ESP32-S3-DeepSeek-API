"""Main entry point for Porfiry Petrovich audiobook assistant.

Connects to Xiaozhi MCP via WebSocket (JSON-RPC 2.0),
registers tools for book reading, and handles voice commands
from the device's LLM.

Protocol: wss://api.xiaozhi.me/mcp/
Based on: https://github.com/78/xiaozhi-esp32/blob/main/docs/mcp-protocol.md
"""

import asyncio
import json
import logging
import sys
import traceback
from typing import Any

import websockets

from config import settings
from state_manager import StateManager

logger = logging.getLogger(__name__)


# ─── MCP Tool Definitions ────────────────────────────────────────────────

READ_BOOK_TOOL = {
    "name": "read_book",
    "description": (
        "Load a book and start reading it aloud. "
        "Returns the chapter announcement and first sentence. "
        "Call get_next_sentence repeatedly to advance through the book. "
        "If the same book was previously stopped, resumes instantly from memory. "
        "Call this when the user says 'прочитай книгу'."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "book_name": {
                "type": "string",
                "description": "Name of the book to read"
            }
        },
        "required": ["book_name"]
    }
}

STOP_TOOL = {
    "name": "stop_reading",
    "description": (
        "Stop reading and save the bookmark. "
        "The reading position is remembered for next time. "
        "Call this when the user says 'стоп', 'остановись'."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {},
        "required": []
    }
}

START_OVER_TOOL = {
    "name": "start_over",
    "description": (
        "Start the current book from the very beginning. "
        "Resets the bookmark so next time it starts fresh. "
        "Call this when the user says 'начни сначала', 'сначала'."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {},
        "required": []
    }
}

LIST_BOOKS_TOOL = {
    "name": "list_books",
    "description": (
        "List all available books in the library. "
        "Call this when the user asks what books are available."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {},
        "required": []
    }
}

NEXT_SENTENCE_TOOL = {
    "name": "get_next_sentence",
    "description": (
        "Get the next sentence to speak while reading a book. "
        "Returns ONE sentence at a time. Call this repeatedly "
        "to advance through the chapter. "
        "When a chapter ends, returns the next chapter title. "
        "Returns empty when the book is finished."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {},
        "required": []
    }
}

PAUSE_TOOL = {
    "name": "pause_reading",
    "description": (
        "Pause reading and save the bookmark. "
        "Call this when the user says 'пауза', 'приостановись'."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {},
        "required": []
    }
}

RESUME_TOOL = {
    "name": "resume_reading",
    "description": (
        "Resume reading after a pause. "
        "Call this when the user says 'продолжить', 'продолжай'."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {},
        "required": []
    }
}

NEXT_CHAPTER_TOOL = {
    "name": "next_chapter",
    "description": (
        "Skip to the next chapter. "
        "Call this when the user says 'следующая глава', 'дальше'."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {},
        "required": []
    }
}

PREV_CHAPTER_TOOL = {
    "name": "prev_chapter",
    "description": (
        "Go back to the previous chapter. "
        "Call this when the user says 'предыдущая глава', 'назад'."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {},
        "required": []
    }
}

GO_TO_CHAPTER_TOOL = {
    "name": "go_to_chapter",
    "description": (
        "Jump to a specific chapter by number. "
        "Call this when the user says 'глава 3', 'начни с главы 5'."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "chapter_number": {
                "type": "string",
                "description": "Chapter number to jump to"
            }
        },
        "required": ["chapter_number"]
    }
}

COMMENT_ON_TOOL = {
    "name": "commentary_on",
    "description": (
        "Enable Porfiry's sarcastic commentary during reading. "
        "Call this when the user says 'включи комментарии', 'комментируй'."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {},
        "required": []
    }
}

COMMENT_OFF_TOOL = {
    "name": "commentary_off",
    "description": (
        "Disable Porfiry's commentary during reading. "
        "Call this when the user says 'выключи комментарии', 'замолчи'."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {},
        "required": []
    }
}

CLEAR_CACHE_TOOL = {
    "name": "clear_cache",
    "description": (
        "Clear the book and sentence caches. "
        "Useful if books have been updated on disk."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {},
        "required": []
    }
}

AVAILABLE_TOOLS = [
    READ_BOOK_TOOL,
    STOP_TOOL,
    START_OVER_TOOL,
    LIST_BOOKS_TOOL,
    NEXT_SENTENCE_TOOL,
    PAUSE_TOOL,
    RESUME_TOOL,
    NEXT_CHAPTER_TOOL,
    PREV_CHAPTER_TOOL,
    GO_TO_CHAPTER_TOOL,
    COMMENT_ON_TOOL,
    COMMENT_OFF_TOOL,
    CLEAR_CACHE_TOOL,
]

# Map tool names to state manager methods
TOOL_METHOD_MAP = {
    "read_book": ("_cmd_read_book", "book_name"),
    "stop_reading": ("_cmd_stop", None),
    "start_over": ("_cmd_start_over", None),
    "list_books": ("_cmd_list_books", None),
    "get_next_sentence": ("get_next_sentence", None),
    "pause_reading": ("_cmd_pause", None),
    "resume_reading": ("_cmd_resume", None),
    "next_chapter": ("_cmd_next_chapter", None),
    "prev_chapter": ("_cmd_prev_chapter", None),
    "go_to_chapter": ("_cmd_go_to_chapter", "chapter_number"),
    "commentary_on": ("_cmd_comment_on", None),
    "commentary_off": ("_cmd_comment_off", None),
    "clear_cache": ("_cmd_clear_cache", None),
}


# ─── MCP Client ──────────────────────────────────────────────────────────

class PorfiryMCPClient:
    """WebSocket MCP client that connects to Xiaozhi and handles JSON-RPC 2.0 messages."""

    def __init__(self):
        self.state_manager = StateManager()
        self._initialized = False

    async def run(self) -> None:
        """Connect to Xiaozhi MCP and listen for messages."""
        logger.info(f"🚀 Starting Porfiry Petrovich MCP client...")

        while True:
            try:
                async with websockets.connect(
                    settings.XIAOZHI_MCP_WS_URI,
                    ping_interval=20,
                    ping_timeout=10,
                ) as ws:
                    logger.info(f"🔌 Connected to Xiaozhi MCP: {settings.XIAOZHI_MCP_WS_URI[:60]}...")
                    self._initialized = False
                    await self._listen_loop(ws)
            except websockets.exceptions.ConnectionClosed:
                logger.warning(f"🔌 Disconnected. Reconnecting in {settings.RECONNECT_DELAY}s...")
                await asyncio.sleep(settings.RECONNECT_DELAY)
            except Exception as e:
                logger.error(f"❌ Connection error: {e}")
                await asyncio.sleep(settings.RECONNECT_DELAY)

    async def stop(self) -> None:
        """Clean shutdown."""
        logger.info("🛑 Shutting down Porfiry Petrovich...")

    async def _listen_loop(self, ws: Any) -> None:
        """Listen for incoming messages from the MCP server."""
        async for raw in ws:
            try:
                data = json.loads(raw)
                await self._handle_message(ws, data)
            except json.JSONDecodeError:
                logger.warning(f"⚠️ Invalid JSON received: {raw[:200]}")
            except Exception as e:
                logger.error(f"❌ Error handling message: {e}\n{traceback.format_exc()}")

    async def _handle_message(
        self,
        ws: Any,
        data: dict,
    ) -> None:
        """Process an incoming JSON-RPC 2.0 message from the MCP server."""
        msg_id = data.get("id")
        method = data.get("method", "")
        logger.debug(f"📩 Received: method={method}, id={msg_id}")

        # ── MCP Protocol Handshake ──────────────────────────────────────
        #
        # Standard MCP handshake sequence:
        #   1. Server sends "initialize"  → Client responds with capabilities
        #   2. Client sends "notifications/initialized"
        #   3. Server sends "tools/list"  → Client responds with tool list
        #   4. Server sends "tools/call"  → Client executes tool
        #
        # Non-standard Xiaozhi "register" approach is also supported
        # as a fallback for older firmware versions.
        # ─────────────────────────────────────────────────────────────────

        if method == "initialize":
            await self._handle_initialize(ws, msg_id, data)
        elif method == "tools/list":
            await self._handle_tools_list(ws, msg_id)
        elif method == "tools/call":
            await self._handle_tool_call(ws, msg_id, data)
        elif method == "ping":
            pong = {"jsonrpc": "2.0", "id": msg_id, "result": "pong"}
            await ws.send(json.dumps(pong))
        elif method == "register":
            # Non-standard Xiaozhi register — just acknowledge
            logger.info(f"📋 Received register request")
            result = {"jsonrpc": "2.0", "id": msg_id, "result": {"registered": True}}
            await ws.send(json.dumps(result))
        else:
            logger.debug(f"⚠️ Unknown method: {method}")

    async def _handle_initialize(
        self,
        ws: Any,
        msg_id: int | None,
        data: dict,
    ) -> None:
        """Handle the MCP initialize handshake.

        Responds with protocol version, capabilities, and server info.
        After sending the initialize response, immediately sends
        'notifications/initialized' to complete the handshake.
        """
        logger.info("🤝 MCP initialize handshake")

        # Extract protocol version from request, default to latest
        client_version = data.get("params", {}).get("protocolVersion", "2024-11-05")

        response = {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": client_version,
                "capabilities": {
                    "tools": {}
                },
                "serverInfo": {
                    "name": "porfiry-audiobook",
                    "version": "1.0.0"
                }
            }
        }
        await ws.send(json.dumps(response))
        logger.info("✅ Sent initialize response")

        # Send notifications/initialized
        notification = {
            "jsonrpc": "2.0",
            "method": "notifications/initialized"
        }
        await ws.send(json.dumps(notification))
        logger.info("✅ Sent notifications/initialized")

        self._initialized = True

    async def _handle_tools_list(
        self,
        ws: Any,
        msg_id: int | None,
    ) -> None:
        """Handle a tools/list request from the server.

        Returns the list of all registered MCP tools.
        """
        logger.info(f"📋 tools/list request — returning {len(AVAILABLE_TOOLS)} tools")

        response = {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "tools": AVAILABLE_TOOLS
            }
        }
        await ws.send(json.dumps(response))
        logger.info(f"📋 Sent {len(AVAILABLE_TOOLS)} tools in response")

    async def _handle_tool_call(
        self,
        ws: Any,
        msg_id: int | None,
        data: dict,
    ) -> None:
        """Handle a tools/call request from the device LLM."""
        tool_name = data.get("params", {}).get("name")
        arguments = data.get("params", {}).get("arguments", {})

        logger.info(f"🛠️ Tool called: {tool_name}, args: {arguments}")

        if tool_name not in TOOL_METHOD_MAP:
            response = {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {
                    "code": -32601,
                    "message": f"Unknown tool: {tool_name}"
                }
            }
            await ws.send(json.dumps(response))
            return

        method_name, arg_key = TOOL_METHOD_MAP[tool_name]
        method = getattr(self.state_manager, method_name)

        try:
            if arg_key:
                arg_value = arguments.get(arg_key, "")
                result_text = await method(arg_value)
            else:
                result_text = await method()

            response_text = result_text or ""

            response = {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": response_text
                        }
                    ],
                    "isError": False
                }
            }
            logger.info(f"✅ Response: {response_text[:100] if response_text else '(empty)'}")

        except Exception as e:
            logger.error(f"❌ Tool error: {e}\n{traceback.format_exc()}")
            response = {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {
                    "code": -32000,
                    "message": f"Internal error: {str(e)}"
                }
            }

        await ws.send(json.dumps(response))


# ─── Entry Point ─────────────────────────────────────────────────────────

def setup_logging() -> None:
    """Configure logging."""
    log_format = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    logging.basicConfig(
        level=getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO),
        format=log_format,
        handlers=[logging.StreamHandler(sys.stdout)],
    )


async def main() -> None:
    """Application entry point."""
    setup_logging()

    if not settings.DEEPSEEK_API_KEY:
        logger.warning("⚠️ DEEPSEEK_API_KEY is not set. Commentary generation will be disabled.")

    client = PorfiryMCPClient()
    try:
        await client.run()
    except KeyboardInterrupt:
        logger.info("Interrupted by user")
    finally:
        await client.stop()


if __name__ == "__main__":
    asyncio.run(main())
