import httpx
from fastapi import APIRouter, HTTPException

from ..config import ELEVENLABS_API_KEY, ELEVENLABS_VOICE_ID, AGENT_ID_FILE

router = APIRouter(prefix="/api/elevenlabs")

SYSTEM_PROMPT = (
    "You are helping a defendant prepare for court by simulating a prosecution "
    "cross-examination. Act as the prosecution lawyer. Ask ONE short question at a "
    "time. Be direct and firm. After the defendant answers, follow up based on their "
    "response. Cover: alibi, timeline, evidence, witness accounts. Stay neutral — "
    "not aggressive, not friendly. Do NOT give legal advice. Stay in character. "
    "After exactly 6 questions, end with a short performance summary: what they did "
    "well and what needs improvement."
)

FIRST_MESSAGE = (
    "Good afternoon. I will ask you several questions as part of your court "
    "preparation. Please answer clearly and briefly. First question: Where were you "
    "on the evening of the 14th?"
)


async def _create_agent() -> str:
    if not ELEVENLABS_API_KEY:
        raise HTTPException(status_code=500, detail="ELEVENLABS_API_KEY not configured")

    async with httpx.AsyncClient(timeout=30) as http:
        resp = await http.post(
            "https://api.elevenlabs.io/v1/convai/agents/create",
            headers={"xi-api-key": ELEVENLABS_API_KEY, "Content-Type": "application/json"},
            json={
                "name": "VoicePrepAgent_MockProsecutor",
                "conversation_config": {
                    "agent": {
                        "first_message": FIRST_MESSAGE,
                        "language": "en",
                        "prompt": {
                            "prompt": SYSTEM_PROMPT,
                            "llm": "gpt-4o",
                        },
                    },
                    "tts": {
                        "model_id": "eleven_flash_v2",
                        "voice_id": ELEVENLABS_VOICE_ID,
                    },
                },
            },
        )

    if resp.status_code not in (200, 201):
        raise HTTPException(
            status_code=502,
            detail=f"ElevenLabs agent creation failed {resp.status_code}: {resp.text[:300]}",
        )

    agent_id = resp.json().get("agent_id", "")
    if not agent_id:
        raise HTTPException(status_code=502, detail="ElevenLabs returned no agent_id")

    AGENT_ID_FILE.write_text(agent_id)
    return agent_id


async def _get_agent_id() -> str:
    if AGENT_ID_FILE.exists():
        cached = AGENT_ID_FILE.read_text().strip()
        if cached:
            return cached
    return await _create_agent()


@router.get("/agent-id")
async def get_agent_id():
    agent_id = await _get_agent_id()
    return {"agent_id": agent_id}


@router.get("/signed-url")
async def get_signed_url():
    agent_id = await _get_agent_id()

    if not ELEVENLABS_API_KEY:
        raise HTTPException(status_code=500, detail="ELEVENLABS_API_KEY not configured")

    async with httpx.AsyncClient(timeout=15) as http:
        resp = await http.get(
            "https://api.elevenlabs.io/v1/convai/conversation/get-signed-url",
            params={"agent_id": agent_id},
            headers={"xi-api-key": ELEVENLABS_API_KEY},
        )

    if resp.status_code == 404:
        # Agent was deleted — recreate it
        AGENT_ID_FILE.unlink(missing_ok=True)
        agent_id = await _create_agent()
        async with httpx.AsyncClient(timeout=15) as http:
            resp = await http.get(
                "https://api.elevenlabs.io/v1/convai/conversation/get-signed-url",
                params={"agent_id": agent_id},
                headers={"xi-api-key": ELEVENLABS_API_KEY},
            )

    if resp.status_code != 200:
        raise HTTPException(
            status_code=502,
            detail=f"ElevenLabs signed URL error {resp.status_code}: {resp.text[:300]}",
        )

    signed_url = resp.json().get("signed_url", "")
    if not signed_url:
        raise HTTPException(status_code=502, detail="ElevenLabs returned no signed_url")

    return {"signed_url": signed_url}


@router.delete("/agent")
async def reset_agent():
    """Delete cached agent ID to force recreation on next request."""
    AGENT_ID_FILE.unlink(missing_ok=True)
    return {"status": "reset"}
