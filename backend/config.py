import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

ELEVENLABS_API_KEY   = os.getenv("ELEVENLABS_API_KEY", "")
DEEPGRAM_API_KEY     = os.getenv("DEEPGRAM_API_KEY", "")
ELEVENLABS_VOICE_ID  = os.getenv("ELEVENLABS_VOICE_ID", "JBFqnCBsd6RMkjVDRZzb")

BASE_DIR     = Path(__file__).parent
AGENT_ID_FILE = BASE_DIR / "agent_id.txt"
FRONTEND_DIR  = BASE_DIR.parent / "frontend"
