import asyncio
import json

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import DEEPGRAM_API_KEY, FRONTEND_DIR
from .routes.deepgram import router as deepgram_router
from .routes.elevenlabs import router as elevenlabs_router

# ── websockets client — handle API difference between v10-12 (legacy) and v13+ ──
try:
    from websockets.asyncio.client import connect as _ws_connect
    _WS_HEADERS_KW = "additional_headers"
except ImportError:
    from websockets import connect as _ws_connect   # type: ignore[no-redef]
    _WS_HEADERS_KW = "extra_headers"


def _dg_connect(url: str, api_key: str):
    """Return an async context manager connecting to Deepgram with auth header."""
    return _ws_connect(url, **{_WS_HEADERS_KW: {"Authorization": f"Token {api_key}"}})


# ── FastAPI app ───────────────────────────────────────────────

app = FastAPI(title="Voice Prep Agent API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(elevenlabs_router)
app.include_router(deepgram_router)


@app.get("/")
async def serve_index():
    return FileResponse(str(FRONTEND_DIR / "index.html"))


if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


# ── Deepgram WebSocket streaming proxy ────────────────────────
#
# Browser  ←──WS──→  FastAPI (/ws/deepgram)  ←──WS──→  Deepgram
#   binary audio  →                         →  binary audio
#   text JSON    →  (CloseStream forwarded)  →  text JSON
#              ←  JSON transcripts          ←  JSON transcripts
#
# The Deepgram API key never leaves the server.

_DG_STREAM_URL = (
    "wss://api.deepgram.com/v1/listen"
    "?model=nova-3"
    "&smart_format=true"
    "&punctuate=true"
    "&interim_results=true"
    "&language=en"
    "&encoding=linear16"
    "&sample_rate=16000"
    "&channels=1"
    "&endpointing=800"
)


@app.websocket("/ws/deepgram")
async def deepgram_ws_proxy(browser_ws: WebSocket):
    await browser_ws.accept()

    if not DEEPGRAM_API_KEY:
        await browser_ws.send_text(json.dumps(
            {"type": "Error", "description": "DEEPGRAM_API_KEY not configured"}
        ))
        await browser_ws.close(code=1008)
        return

    try:
        async with _dg_connect(_DG_STREAM_URL, DEEPGRAM_API_KEY) as dg_ws:

            close_sent = False

            async def browser_to_dg() -> None:
                nonlocal close_sent
                try:
                    while True:
                        frame = await browser_ws.receive()
                        if frame["type"] == "websocket.disconnect":
                            return
                        if frame.get("bytes"):
                            await dg_ws.send(frame["bytes"])
                        elif frame.get("text"):
                            await dg_ws.send(frame["text"])
                            try:
                                if json.loads(frame["text"]).get("type") == "CloseStream":
                                    close_sent = True
                                    return          # let dg_to_browser drain final results
                            except (json.JSONDecodeError, AttributeError):
                                pass
                except (WebSocketDisconnect, Exception):
                    pass
                finally:
                    if not close_sent:
                        try:
                            await dg_ws.send(json.dumps({"type": "CloseStream"}))
                            close_sent = True
                        except Exception:
                            pass

            async def dg_to_browser() -> None:
                try:
                    async for msg in dg_ws:
                        text = msg if isinstance(msg, str) else msg.decode("utf-8")
                        await browser_ws.send_text(text)
                except Exception:
                    pass

            t_b2d = asyncio.create_task(browser_to_dg())
            t_d2b = asyncio.create_task(dg_to_browser())

            done, pending = await asyncio.wait(
                {t_b2d, t_d2b},
                return_when=asyncio.FIRST_COMPLETED,
            )

            if t_b2d in done:
                # Browser finished (sent CloseStream or disconnected).
                # Give Deepgram up to 8 s to send final results before giving up.
                try:
                    await asyncio.wait_for(t_d2b, timeout=8.0)
                except (asyncio.TimeoutError, Exception):
                    pass
                if not t_d2b.done():
                    t_d2b.cancel()
                    try:
                        await t_d2b
                    except asyncio.CancelledError:
                        pass
            else:
                # Deepgram closed first — stop the browser reader.
                t_b2d.cancel()
                try:
                    await t_b2d
                except asyncio.CancelledError:
                    pass

    except Exception as e:
        try:
            await browser_ws.send_text(json.dumps(
                {"type": "Error", "description": f"Proxy error: {e}"}
            ))
        except Exception:
            pass
    finally:
        try:
            await browser_ws.close()
        except Exception:
            pass
