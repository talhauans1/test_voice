# ARCHITECTURE.md — Voice Prep Agent

> Complete technical reference for the Voice Prep Agent platform comparison
> application. Intended audience: any developer picking this project up cold,
> including future-you months from now.

---

## Table of Contents

1. [Project Overview](#1-project-overview)
2. [Tech Stack](#2-tech-stack)
3. [Architecture Diagram](#3-architecture-diagram)
4. [ElevenLabs Integration](#4-elevenlabs-integration)
5. [Deepgram Integration](#5-deepgram-integration)
6. [The 5 Cross-Examination Questions](#6-the-5-cross-examination-questions)
7. [Key Bugs and Fixes](#7-key-bugs-and-fixes)
8. [Project Structure](#8-project-structure)
9. [How to Run Locally](#9-how-to-run-locally)
10. [How It's Deployed](#10-how-its-deployed)
11. [Results Summary](#11-results-summary)

---

## 1. Project Overview

### What it is

A side-by-side web interface that runs **ElevenLabs Conversational AI** and
**Deepgram** simultaneously, giving a defendant (or legal client) practice
answering cross-examination questions posed by an AI mock prosecutor.

Both panels use identical questions and measure the same session metrics
(latency, confidence, turn count), so the test is directly comparable.

### Why it exists

The production "Voice Prep Agent" product will use one of these two platforms
for its voice AI layer. Before committing to one, this test harness was built
to gather live, real-world data on:

- **Conversation latency** — how long does the user wait between speaking and
  hearing the agent's response?
- **Transcription accuracy** — how well does the STT handle legal terminology
  and casual speech?
- **Voice quality** — does the TTS sound natural enough for a defendant to take
  it seriously?
- **Developer experience** — how complex is the integration to build and
  maintain?

The answer to all four questions determines which platform goes into production.

---

## 2. Tech Stack

| Layer | Technology | Why |
|-------|-----------|-----|
| Backend | **FastAPI** (Python) | Async-first, native WebSocket support, automatic OpenAPI docs, fast to scaffold |
| Backend HTTP client | **httpx** | Async HTTP with no SDK version lock-in; both ElevenLabs and Deepgram REST APIs are called directly |
| Backend WS client | **websockets ≥10.0** | Low-level async WebSocket client needed for the Deepgram proxy; no higher-level abstraction required |
| Environment | **python-dotenv** | Standard `.env` file loading for API keys |
| File upload | **python-multipart** | FastAPI dependency for `UploadFile` in the `/api/deepgram/transcribe` endpoint |
| ASGI server | **uvicorn[standard]** | Recommended production ASGI server for FastAPI |
| Frontend | **Vanilla HTML/CSS/JS** | No framework needed — the UI is two panels with buttons; a framework would add complexity with zero benefit |
| Audio capture/playback | **Web Audio API** (browser-native) | `AudioContext` + `ScriptProcessorNode` give raw PCM access without any JS library |
| Deployment | **Railway** | PaaS with GitHub auto-deploy and environment variable management |

**No Python voice AI SDKs** are used in the web app backend. The Deepgram SDK
(`deepgram-sdk`) and ElevenLabs SDK (`elevenlabs`) are only in
`requirements-local.txt` for the original standalone CLI test scripts. The web
app talks to both APIs directly over HTTP/WebSocket using `httpx` and
`websockets`. This avoids SDK version churn and keeps the dependency surface
small.

---

## 3. Architecture Diagram

### ElevenLabs — Signed URL approach

```
Browser                      FastAPI backend              ElevenLabs cloud
  │                               │                              │
  │── GET /api/elevenlabs/  ──────►│                              │
  │       signed-url              │── GET /v1/convai/            │
  │                               │   conversation/get-signed-url►│
  │                               │◄─ {"signed_url":"wss://..."}  │
  │◄── {"signed_url":"wss://..."}──│                              │
  │                               │                              │
  │──── WebSocket(signed_url) ─────────────────────────────────►│
  │                                                              │
  │◄──── PCM audio chunks (agent speech) ───────────────────────│
  │───── PCM audio chunks (mic) ────────────────────────────────►│
  │◄──── JSON events (transcript, ping, metadata) ──────────────│
```

The browser connects **directly** to ElevenLabs after receiving the signed URL.
The backend is not in the audio path at all — it only handled the one-time
URL fetch. The API key never reaches the browser.

### Deepgram — Full proxy approach

```
Browser                      FastAPI backend              Deepgram cloud
  │                               │                              │
  │── WebSocket /ws/deepgram ─────►│── WebSocket wss://          │
  │                               │   api.deepgram.com/v1/listen►│
  │                               │   (Authorization: Token ...) │
  │                                                              │
  │───── binary PCM (mic) ────────►│──── binary PCM ────────────►│
  │◄──── JSON Results (partial) ───│◄─── JSON Results ───────────│
  │◄──── JSON Results (final) ─────│◄─── JSON Results ───────────│
  │───── {"type":"CloseStream"} ───►│──── CloseStream ────────────►│
  │◄──── JSON Metadata ────────────│◄─── Metadata ───────────────│
```

The backend acts as a **transparent bidirectional proxy** for the entire
lifetime of the recording. The Deepgram API key is injected by the backend into
the `Authorization` header when connecting to Deepgram. The browser never sees
it.

### Why the two approaches differ

ElevenLabs built a **signed URL mechanism** specifically for browser clients:
the backend requests a short-lived `wss://` URL that encodes temporary
credentials. The browser can connect directly with that URL; no API key is
needed.

Deepgram's live transcription API (`/v1/listen`) requires the API key on every
connection via an `Authorization: Token <key>` header. There is no
browser-safe signed URL equivalent. The only secure option is a server-side
proxy that injects the key.

---

## 4. ElevenLabs Integration

### API access

Calls go directly to the ElevenLabs REST API using `httpx`. No ElevenLabs SDK
is used in the backend. The API key is passed in the `xi-api-key` header.

### Agent creation and persistence

On first use, the backend calls:

```
POST https://api.elevenlabs.io/v1/convai/agents/create
```

The returned `agent_id` is written to `backend/agent_id.txt`. On every
subsequent server start, this file is read and the existing agent is reused —
no new agent is created. This matters because:

- Agent creation has a cold-start cost (several seconds).
- Each created agent shows up in your ElevenLabs dashboard; creating a new one
  on every restart pollutes the list.

If the agent has been manually deleted from the ElevenLabs dashboard, the
`/api/elevenlabs/signed-url` endpoint detects the resulting 404 response,
deletes `agent_id.txt`, recreates the agent, and retries.

To force recreation manually:

```bash
# Delete the cache file
del backend\agent_id.txt

# Or call the reset endpoint
curl -X DELETE http://localhost:8000/api/elevenlabs/agent
```

### System prompt (mock prosecutor)

```
You are helping a defendant prepare for court by simulating a prosecution
cross-examination. Act as the prosecution lawyer. Ask ONE short question at a
time. Be direct and firm. After the defendant answers, follow up based on their
response. Cover: alibi, timeline, evidence, witness accounts. Stay neutral —
not aggressive, not friendly. Do NOT give legal advice. Stay in character.
After exactly 6 questions, end with a short performance summary: what they did
well and what needs improvement.
```

### Agent configuration

| Field | Value | Notes |
|-------|-------|-------|
| LLM | `gpt-4o` | Used for the agent's reasoning and response generation |
| TTS model | `eleven_flash_v2` | **Must** be `flash v2` or a turbo model — see constraint below |
| Voice | `JBFqnCBsd6RMkjVDRZzb` (default) | Overridable via `ELEVENLABS_VOICE_ID` env var |
| First message | `"Good afternoon. I will ask you several questions..."` | Hardcoded; agent speaks first |
| Language | `en` | |

> **Critical constraint — TTS model for English agents:**
> ElevenLabs Conversational AI agents with `language: "en"` enforce a
> restriction: the TTS model must be either a "turbo" model or `eleven_flash_v2`.
> Using `eleven_flash_v2_5` (which works fine for standalone TTS) causes an
> error at agent creation time. Use exactly `"model_id": "eleven_flash_v2"`.

### Required API key permissions

The ElevenLabs API key needs the **ElevenAgents: Write** permission enabled.
Without it, agent creation returns HTTP 401 with `missing_permissions`. This
permission is not enabled by default on new keys — you must toggle it in the
ElevenLabs dashboard under API Keys → key settings.

### Signed URL flow

```
GET https://api.elevenlabs.io/v1/convai/conversation/get-signed-url?agent_id={id}
```

- `agent_id` is a **query parameter**, not a path segment.
- The URL uses a **hyphen** (`get-signed-url`), not an underscore.
  (Using `get_signed_url` returns 404 with a misleading error message.)
- Returns `{"signed_url": "wss://api.elevenlabs.io/v1/convai/conversation/..."}`.
- The signed URL is short-lived (minutes). Request a fresh one for each new
  conversation — do not cache it.

### Audio streaming (browser-side)

**Microphone capture:**

```javascript
this.captureCtx = new AudioContext({ sampleRate: 16000 });
const source = captureCtx.createMediaStreamSource(micStream);
const processor = captureCtx.createScriptProcessor(4096, 1, 1);
processor.onaudioprocess = (e) => {
  const f32 = e.inputBuffer.getChannelData(0);
  // Convert Float32 → Int16 PCM, base64-encode, send as JSON
  ws.send(JSON.stringify({ user_audio_chunk: base64EncodedPCM }));
};
```

**Agent audio playback:**

The agent returns raw 16-bit PCM (not MP3). The format is declared in the
`conversation_initiation_metadata` event (`pcm_16000`, `pcm_22050`, etc.).
Chunks arrive as base64-encoded strings in `audio` events.

Each chunk is decoded, converted to Float32, and scheduled on a playback
`AudioContext` using a queue (`nextPlayTime`):

```javascript
const src = playbackCtx.createBufferSource();
src.buffer = audioBuffer;
src.start(nextPlayTime);
nextPlayTime += audioBuffer.duration;
```

This prevents gaps and glitches when chunks arrive in rapid succession.

### Conversation event types handled

| Event type | Action |
|-----------|--------|
| `conversation_initiation_metadata` | Read `agent_output_audio_format` to set playback sample rate |
| `audio` | Decode base64 PCM, enqueue for playback |
| `agent_response` | Add to transcript, increment turn counter, measure latency |
| `user_transcript` | Add to transcript, stamp time for latency calculation |
| `ping` | Respond with `{"type":"pong","event_id":...}` to keep connection alive |
| `conversation_ended` | Trigger stop/cleanup |

---

## 5. Deepgram Integration

### API access

All calls use `httpx` (REST) and `websockets` (streaming). The Deepgram SDK
(`deepgram-sdk`) is **not** used in the web app backend. It is only in
`requirements-local.txt` for the original CLI test scripts.

> **Why no SDK?** The `deepgram-sdk` went through breaking API changes between
> v2 and v7 (see [Section 7](#7-key-bugs-and-fixes)). Using the REST and
> WebSocket APIs directly via `httpx`/`websockets` removes the SDK as a
> dependency vector entirely.

### TTS — Deepgram Aura

```
POST https://api.deepgram.com/v1/speak?model=aura-2-asteria-en&encoding=mp3
Authorization: Token {DEEPGRAM_API_KEY}
Content-Type: application/json

{"text": "question text here"}
```

Returns MP3 audio. The backend streams it to the browser as `audio/mpeg`. The
browser plays it via `new Audio(url)` with an `onended` Promise.

### STT — Approach 1 (abandoned): REST batch transcription

The first implementation recorded 10 seconds of audio in the browser, uploaded
it to `POST /api/deepgram/transcribe`, which forwarded the file to:

```
POST https://api.deepgram.com/v1/listen?model=nova-3&smart_format=true&punctuate=true&language=en
```

This worked but felt disconnected: the user had to wait until the recording
finished, then wait another 3–11 seconds for the API call to return. There was
no visual feedback during recording. The endpoint still exists in the codebase
(`backend/routes/deepgram.py`) but is no longer used by the UI.

### STT — Approach 2 (current): Real-time WebSocket streaming proxy

The backend opens a WebSocket to Deepgram when the browser connects to
`/ws/deepgram`, injecting the API key:

```
wss://api.deepgram.com/v1/listen
  ?model=nova-3
  &smart_format=true
  &punctuate=true
  &interim_results=true    ← enables word-by-word live partials
  &language=en
  &encoding=linear16
  &sample_rate=16000
  &channels=1
  &endpointing=800         ← 800ms silence triggers end-of-utterance
Authorization: Token {DEEPGRAM_API_KEY}
```

The backend `deepgram_ws_proxy` function runs two concurrent asyncio tasks:

- `browser_to_dg` — reads frames from the browser (binary PCM or text JSON)
  and forwards them to Deepgram.
- `dg_to_browser` — reads messages from Deepgram and forwards them to the
  browser.

```python
t_b2d = asyncio.create_task(browser_to_dg())
t_d2b = asyncio.create_task(dg_to_browser())

done, _ = await asyncio.wait({t_b2d, t_d2b}, return_when=asyncio.FIRST_COMPLETED)

if t_b2d in done:
    # Browser sent CloseStream. Give Deepgram 8 s to flush final results.
    await asyncio.wait_for(t_d2b, timeout=8.0)
```

### CloseStream and graceful shutdown

When the user clicks "Stop Recording", the browser sends:

```json
{"type": "CloseStream"}
```

This is forwarded to Deepgram, which flushes any partial transcript as a final
`Results` message and then sends a `Metadata` message summarising the session
(duration, model used, etc.).

**The 8-second drain timeout is critical.** Without it, the proxy would close
the connection immediately after forwarding CloseStream, and the browser would
never receive the final `Results` or `Metadata` — the last words the user
spoke would be lost and the metrics would not update.

### Deepgram message types handled (browser-side)

| Message type | Action |
|-------------|--------|
| `Results` with `is_final: false` | Update live partial transcript element (pulsing blue border) |
| `Results` with `is_final: true` | Lock transcript entry (solid green border), record confidence |
| `Metadata` | Update API response time + avg confidence metrics, trigger auto-advance to next question |
| `Error` | Display error message, teardown |

### No automatic end-of-speech detection

Unlike ElevenLabs (which has built-in VAD and automatically knows when the
user stops speaking), the Deepgram panel requires the user to **manually click
"Stop Recording"** after each answer. The `endpointing=800` parameter makes
Deepgram mark utterances as final after 800ms of silence, but the connection
stays open — only CloseStream terminates it and triggers the auto-advance
logic.

Implementing true automatic end-of-speech (e.g. stopping after a long silence)
is a future improvement.

### websockets library compatibility

The `websockets` library changed its asyncio API in v13:

| Version | Import | Header param |
|---------|--------|-------------|
| < 13 (legacy) | `from websockets import connect` | `extra_headers=` |
| ≥ 13 (v13, v14, v15, v16) | `from websockets.asyncio.client import connect` | `additional_headers=` |

The backend handles both with a try/except at import time:

```python
try:
    from websockets.asyncio.client import connect as _ws_connect
    _WS_HEADERS_KW = "additional_headers"
except ImportError:
    from websockets import connect as _ws_connect
    _WS_HEADERS_KW = "extra_headers"
```

---

## 6. The 5 Cross-Examination Questions

Both panels use **these exact 5 questions** in this order. This alignment was
deliberate — the original ElevenLabs panel used 6 generic free-form turns while
the Deepgram panel used 5 fixed questions, making comparison impossible.
Both were unified to the same 5 fixed questions for apples-to-apples testing.

| # | Question |
|---|---------|
| 1 | Good afternoon. Let us begin. Where were you on the evening of the 14th of June? |
| 2 | You mentioned you were at home. Can you tell me exactly what time you arrived home that evening, and whether anyone can confirm this? |
| 3 | CCTV footage shows a vehicle matching your description near the warehouse at 9:47 PM. How do you explain your vehicle being in that area if you were at home? |
| 4 | You mentioned your neighbour can confirm your whereabouts. Have you spoken to your neighbour about this incident before today? |
| 5 | Thank you. Final question — is there any other evidence you would like to present to support your alibi? |

The ElevenLabs panel begins with a fixed opening line ("Good afternoon. I will
ask you several questions...") and then the agent improvises based on responses,
while the Deepgram panel always reads exactly these 5 questions via TTS.

---

## 7. Key Bugs and Fixes

These are documented as a troubleshooting reference — ordered roughly
chronologically.

---

### BUG 1 — pyaudio/pygame fail to build on Windows Python 3.14

**Symptom:** `pip install pyaudio` fails with a compiler error; no prebuilt
wheel exists for Python 3.14.

**Cause:** PyAudio wheels on PyPI only exist for specific Python versions.
Python 3.14 (at the time) had no wheel available.

**Fix:** Downgrade the local environment to **Python 3.11**, which has a
prebuilt wheel. Python 3.11 is also the version used on Railway, ensuring
local/prod parity.

```bash
py -3.11 -m venv venv
```

---

### BUG 2 — pyaudio/pygame fail to build on Railway (Linux)

**Symptom:** Railway deployment fails with a build error during
`pip install -r requirements.txt`:
```
error: command 'gcc' failed: No such file or directory
```
or a PortAudio header not found error.

**Cause:** `pyaudio` requires the PortAudio C library to be installed on the
system. Railway's Linux containers don't have it. `pygame` has similar native
build issues.

**Fix:** Remove `pyaudio` and `pygame` from `requirements.txt` entirely.
The web app doesn't use them — the browser handles microphone access natively
via the Web Audio API. Move them to `requirements-local.txt` for local
development of the original CLI test scripts only.

---

### BUG 3 — ElevenLabs 401 "missing_permissions"

**Symptom:**
```json
{"detail": "ElevenLabs agent creation failed 401: missing_permissions"}
```

**Cause:** The ElevenLabs API key did not have the **ElevenAgents: Write**
permission enabled.

**Fix:** In the ElevenLabs dashboard → API Keys → select the key → enable
"ElevenAgents: Write". This permission is off by default.

---

### BUG 4 — ElevenLabs "English Agents must use turbo or flash v2"

**Symptom:** Agent creation returns an error stating the TTS model is invalid
for English conversational agents.

**Cause:** `eleven_flash_v2_5` was used. This model works for standalone TTS
calls but is not supported for Conversational AI agents with `language: "en"`.

**Fix:** Use `"model_id": "eleven_flash_v2"` (without the `_5` suffix) in the
agent creation payload's `tts` config block.

---

### BUG 5 — ElevenLabs signed URL returns 404 "conversation not found"

**Symptom:**
```
ElevenLabs signed URL error 404: conversation_not_found —
Conversation with id get_signed_url not found
```

**Cause:** The signed URL endpoint was being called as:
```
GET /v1/convai/conversations/get_signed_url   ← WRONG (plural, underscore)
```
instead of:
```
GET /v1/convai/conversation/get-signed-url?agent_id=...   ← CORRECT
```

Two mistakes: `conversations` (plural) vs `conversation` (singular), and
`get_signed_url` (underscore) vs `get-signed-url` (hyphen). The error message
is misleading because it looks like an agent lookup error.

**Fix:** Correct the URL in `backend/routes/elevenlabs.py`, both in the
initial call and in the retry-after-recreation path.

---

### BUG 6 — Deepgram SDK v7 breaking changes

**Symptom (multiple errors):**

```python
ImportError: cannot import name 'SpeakOptions' from 'deepgram'
AttributeError: 'AsyncListenWebSocketClient' has no attribute 'send_audio'
AttributeError: 'DeepgramClient' has no attribute 'listen.v1'
```

**Cause:** The Deepgram Python SDK (`deepgram-sdk`) completely redesigned its
API surface in v7. Code written for v2/v3 is incompatible.

Key v7 changes:
- `SpeakOptions` no longer exists — use query params directly
- `send_audio()` is now `send_media()`
- `client.listen.v1.connect()` is no longer a context manager in the same way
- Event type names moved to `EventType.MESSAGE` etc.

**Fix:** The web app backend does **not** use the Deepgram SDK at all. All
Deepgram calls are made directly via `httpx` (REST) and `websockets` (WS),
bypassing the SDK entirely. The SDK is only used in `deepgram_voice_prep_test.py`
(the original standalone CLI test script).

---

### BUG 7 — Deepgram "did not receive audio data within timeout"

**Symptom:** Deepgram closes the WebSocket almost immediately with an error
message about not receiving audio.

**Cause:** The microphone audio stream was not started before the WebSocket
connection was opened. There was a race condition where the connection was
established but the `onaudioprocess` callback hadn't fired yet, so Deepgram
timed out waiting for the first audio packet.

**Fix:** Ensure the `AudioContext` and `ScriptProcessorNode` are created and
connected **inside the `ws.onopen` handler** — guaranteeing that audio starts
flowing immediately after the connection is confirmed open.

---

### BUG 8 — Railway "Application failed to respond"

**Symptom:** Railway deployment succeeds (build passes, app starts) but the
assigned domain returns a 502 or "Application failed to respond".

**Cause:** Railway assigns a random port to each deployment via the `$PORT`
environment variable. The uvicorn start command in Railway's dashboard was
hardcoded to `--port 8000`, but Railway was routing traffic to a different
port.

**Fix:** Use `$PORT` in the start command so uvicorn binds to whichever port
Railway assigns:

```bash
uvicorn backend.main:app --host 0.0.0.0 --port $PORT
```

Verify the actual bound port in Railway's deploy logs:
```
Uvicorn running on http://0.0.0.0:XXXX
```

Then confirm the Railway domain's "target port" setting matches that port.

---

### BUG 9 — Transcript not clearing between questions

**Symptom:** When the Deepgram panel auto-advances to question 2, the
transcript area still shows question 1's answer, causing all 5 answers to
accumulate in one scrolling block.

**Cause:** The transcript `innerHTML` was only cleared at session start, not
at the start of each individual question.

**Fix:** `this.transcript.innerHTML = ''` is now the very first line of
`_runQuestion(index)`, so the display is always blank before TTS plays for the
new question.

---

## 8. Project Structure

```
g:\Vooice_testing\
│
├── backend/
│   ├── __init__.py                  Python package marker
│   ├── main.py                      FastAPI app: CORS, static files, REST routers,
│   │                                  and the /ws/deepgram WebSocket proxy
│   ├── config.py                    Loads .env; exports API keys and file paths
│   ├── agent_id.txt                 Cached ElevenLabs agent ID (created on first run;
│   │                                  not committed to git)
│   └── routes/
│       ├── elevenlabs.py            /api/elevenlabs/* — agent creation, signed URL,
│       │                              agent reset endpoint
│       └── deepgram.py              /api/deepgram/* — questions list, TTS, REST
│                                      transcribe (legacy, still present but unused by UI)
│
├── frontend/
│   ├── index.html                   Two-panel layout; no JS framework
│   ├── style.css                    All styles: layout, panels, transcript entries,
│   │                                  status badges, live/final entry animations
│   ├── elevenlabs-panel.js          ElevenLabs panel class: signed URL fetch, WebSocket
│   │                                  management, PCM capture, PCM playback queue
│   ├── deepgram-panel.js            Deepgram panel class: TTS playback, WS streaming,
│   │                                  live transcript, auto-advance session loop
│   └── app.js                       DOMContentLoaded entry point: instantiates both
│                                      panel classes, wires mic-permission warning
│
├── requirements.txt                 Web app backend only (6 packages); used by Railway
├── requirements-local.txt           Standalone CLI test scripts only (deepgram-sdk,
│                                      elevenlabs, pygame, pyaudio); Windows only
│
├── elevenlabs_voice_prep_test.py    Original standalone CLI test (ElevenLabs SDK,
│                                      pyaudio for mic, pygame for speaker)
├── deepgram_voice_prep_test.py      Original standalone CLI test (Deepgram SDK,
│                                      pyaudio for mic, pygame for speaker)
│
├── .env                             Real API keys — NEVER commit (in .gitignore)
├── .env.example                     Template with placeholder values — safe to commit
└── ARCHITECTURE.md                  This document
```

---

## 9. How to Run Locally

### Prerequisites

- Python 3.11 (not 3.12+ if you need the local CLI test scripts; 3.11 has
  prebuilt pyaudio wheels)
- A microphone
- ElevenLabs API key with **ElevenAgents: Write** permission enabled
- Deepgram API key

### Step-by-step

```bash
# 1. Create and activate a virtual environment
python -m venv venv
venv\Scripts\activate          # Windows
# source venv/bin/activate     # macOS / Linux

# 2. Install web app dependencies
pip install -r requirements.txt

# 3. Set up environment variables
copy .env.example .env         # Windows
# cp .env.example .env         # macOS / Linux
```

Edit `.env`:
```
ELEVENLABS_API_KEY=el_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
DEEPGRAM_API_KEY=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
ELEVENLABS_VOICE_ID=JBFqnCBsd6RMkjVDRZzb   # optional — this is the default
```

```bash
# 4. Start the backend
uvicorn backend.main:app --reload --port 8000

# 5. Open the app
# Navigate to http://localhost:8000
```

### Optional: install local CLI test script dependencies (Windows only)

```bash
pip install -r requirements-local.txt
# If pyaudio fails (missing PortAudio C library):
pip install pipwin && pipwin install pyaudio
```

---

## 10. How It's Deployed

**Platform:** [Railway](https://railway.app)

### Environment variables (set in Railway dashboard)

| Variable | Description |
|---------|-------------|
| `ELEVENLABS_API_KEY` | ElevenLabs API key (ElevenAgents: Write permission required) |
| `DEEPGRAM_API_KEY` | Deepgram API key |
| `ELEVENLABS_VOICE_ID` | Optional — defaults to `JBFqnCBsd6RMkjVDRZzb` |

### Build command

Railway auto-detects Python and runs:
```bash
pip install -r requirements.txt
```

### Start command

```bash
uvicorn backend.main:app --host 0.0.0.0 --port $PORT
```

**`$PORT` is critical.** Railway assigns a different port on each deploy. The
domain router will only reach the app if uvicorn binds to exactly that port.
Never hardcode `--port 8000` in the Railway start command.

### Port-matching gotcha

After deploying:
1. Open Railway's deploy logs and find the line:
   ```
   Uvicorn running on http://0.0.0.0:XXXX
   ```
2. In Railway dashboard → your service → Settings → Networking → check that
   the domain's "target port" matches `XXXX`.

If the target port doesn't match, the domain will return 502 even though the
app is running fine internally.

### Static files

The frontend is served directly by FastAPI using `StaticFiles`:
```python
app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")
```

No separate static host (S3, CDN, Nginx) is needed. Railway serves everything
from the single uvicorn process.

### `agent_id.txt` on Railway

Railway deployments are ephemeral — the filesystem resets on each deploy. This
means `backend/agent_id.txt` is lost on every redeploy, so the ElevenLabs
agent will be recreated on the first request after each deploy.

This is acceptable for a test environment. For production, persist the agent ID
in an environment variable or a small database.

---

## 11. Results Summary

Live testing with real conversations produced the following headline numbers:

| Metric | ElevenLabs | Deepgram |
|--------|-----------|---------|
| Avg conversation latency | ~345–514 ms | ~4,500–5,500 ms |
| Voice quality | Natural, human-like | Robotic, clearly synthetic |
| End-of-speech detection | Automatic (VAD built-in) | Manual (user clicks Stop) |
| Transcription accuracy | High (handled legal terms) | High (Nova-3 is accurate) |
| Integration complexity | Moderate (signed URL dance) | Moderate (proxy pattern) |

**Recommendation: ElevenLabs for production.**

The ~10× latency advantage is decisive for a legal preparation tool where the
user needs to feel like they are in a real back-and-forth conversation. The
natural voice quality also better simulates the stress of a real courtroom.

Deepgram remains a strong consideration for:
- **Cost-sensitive deployments** — Deepgram's pricing is significantly lower
  at scale.
- **Self-hosted or on-premise requirements** — Deepgram offers on-prem
  deployment; ElevenLabs does not.
- **Pure transcription use cases** (no TTS needed) — Nova-3's accuracy is
  excellent.
