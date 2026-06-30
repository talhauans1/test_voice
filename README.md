# Voice Prep Agent — Platform Comparison

Web interface to test **ElevenLabs** and **Deepgram** side by side for a
legal-tech cross-examination preparation tool.

---

## Local Setup

### 1. Create and activate a virtual environment

```bash
python -m venv venv

# Windows
venv\Scripts\activate

# macOS / Linux
source venv/bin/activate
```

### 2. Install dependencies

```bash
pip install -r requirements.txt
```

> **Note — local test scripts only:** `deepgram_voice_prep_test.py` and
> `elevenlabs_voice_prep_test.py` use `pyaudio` and `pygame` for direct
> microphone/speaker access. These are **not** needed by the web app.
> To run those scripts locally:
> ```bash
> pip install -r requirements-local.txt
> ```
> `pyaudio` requires PortAudio. On Windows, if the pip wheel fails:
> `pip install pipwin && pipwin install pyaudio`

### 3. Add API keys

Copy `.env.example` to `.env` and fill in your keys:

```bash
copy .env.example .env   # Windows
cp .env.example .env     # macOS / Linux
```

Edit `.env`:
```
ELEVENLABS_API_KEY=your_key_here
DEEPGRAM_API_KEY=your_key_here
```

### 4. Run the backend

From the project root (`g:\Vooice_testing\` or wherever you cloned):

```bash
uvicorn backend.main:app --reload --port 8000
```

### 5. Open the app

Navigate to **http://localhost:8000** in your browser.

---

## Architecture

```
backend/
  main.py              FastAPI app — serves API + static frontend
  config.py            Env vars + paths
  routes/
    elevenlabs.py      /api/elevenlabs/* — agent creation + signed URL
    deepgram.py        /api/deepgram/*   — TTS + STT

frontend/
  index.html           Two-panel UI
  style.css            Professional legal/tech styling
  elevenlabs-panel.js  WebSocket + real-time audio (ElevenLabs panel)
  deepgram-panel.js    TTS playback + 10s recording + transcription
  app.js               Initialises both panels
```

## How it works

### ElevenLabs panel
1. Backend creates a Conversational AI agent once (ID cached in `backend/agent_id.txt`)
2. On "Start Conversation", browser fetches a **signed WebSocket URL** from the backend
3. Browser connects **directly** to ElevenLabs WebSocket — API key never leaves the server
4. 16 kHz PCM audio streams from mic → ElevenLabs → PCM audio back → browser speaker
5. Conversation auto-stops after 6 agent turns and shows a performance summary

### Deepgram panel
1. Backend serves cross-examination question audio via Deepgram TTS (`/api/deepgram/tts/{n}`)
2. Browser plays the audio, then opens a WebSocket to `/ws/deepgram` (backend proxy)
3. Browser streams 16 kHz PCM mic audio → backend → Deepgram Nova-3 live STT
4. Live partial transcripts appear word-by-word; user clicks "Stop Recording" when done
5. Backend forwards `CloseStream` → Deepgram flushes final transcript + Metadata
6. All 5 questions run automatically in sequence after a single "Start Questions" click

---

## Notes
- **API keys stay on the server** — the browser only receives a short-lived signed URL
- The ElevenLabs agent is created once on first request; delete `backend/agent_id.txt`
  or call `DELETE /api/elevenlabs/agent` to force recreation
- This is a local proof-of-concept — no auth, no database, no deployment config
