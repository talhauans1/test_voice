import time
import httpx
from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import Response

from ..config import DEEPGRAM_API_KEY

router = APIRouter(prefix="/api/deepgram")

QUESTIONS = [
    "Good afternoon. Let us begin. Where were you on the evening of the 14th of June?",
    "You mentioned you were at home. Can you tell me exactly what time you arrived home that evening, and whether anyone can confirm this?",
    "CCTV footage shows a vehicle matching your description near the warehouse at 9:47 PM. How do you explain your vehicle being in that area if you were at home?",
    "You mentioned your neighbour can confirm your whereabouts. Have you spoken to your neighbour about this incident before today?",
    "Thank you. Final question — is there any other evidence you would like to present to support your alibi?",
]


@router.get("/questions")
async def get_questions():
    return QUESTIONS


@router.get("/tts/{index}")
async def get_tts(index: int):
    if index < 0 or index >= len(QUESTIONS):
        raise HTTPException(status_code=404, detail="Question index out of range")

    if not DEEPGRAM_API_KEY:
        raise HTTPException(status_code=500, detail="DEEPGRAM_API_KEY not configured")

    text = QUESTIONS[index]

    async with httpx.AsyncClient(timeout=30) as http:
        resp = await http.post(
            "https://api.deepgram.com/v1/speak",
            params={"model": "aura-2-asteria-en", "encoding": "mp3"},
            headers={
                "Authorization": f"Token {DEEPGRAM_API_KEY}",
                "Content-Type": "application/json",
            },
            json={"text": text},
        )

    if resp.status_code != 200:
        raise HTTPException(
            status_code=502, detail=f"Deepgram TTS error {resp.status_code}: {resp.text[:300]}"
        )

    return Response(
        content=resp.content,
        media_type="audio/mpeg",
        headers={"Cache-Control": "no-cache"},
    )


@router.post("/transcribe")
async def transcribe(audio: UploadFile = File(...)):
    if not DEEPGRAM_API_KEY:
        raise HTTPException(status_code=500, detail="DEEPGRAM_API_KEY not configured")

    audio_bytes = await audio.read()
    content_type = audio.content_type or "audio/webm"

    t0 = time.perf_counter()

    async with httpx.AsyncClient(timeout=60) as http:
        resp = await http.post(
            "https://api.deepgram.com/v1/listen",
            params={
                "model": "nova-3",
                "smart_format": "true",
                "punctuate": "true",
                "language": "en",
            },
            headers={
                "Authorization": f"Token {DEEPGRAM_API_KEY}",
                "Content-Type": content_type,
            },
            content=audio_bytes,
        )

    elapsed_ms = round((time.perf_counter() - t0) * 1000)

    if resp.status_code != 200:
        raise HTTPException(
            status_code=502, detail=f"Deepgram STT error {resp.status_code}: {resp.text[:300]}"
        )

    data = resp.json()

    try:
        alt = data["results"]["channels"][0]["alternatives"][0]
        transcript = alt.get("transcript", "")
        confidence = alt.get("confidence", 0.0)
        word_count = len(alt.get("words", []))
    except (KeyError, IndexError):
        raise HTTPException(status_code=502, detail="Unexpected Deepgram response structure")

    return {
        "transcript": transcript,
        "confidence": confidence,
        "elapsed_ms": elapsed_ms,
        "word_count": word_count,
    }
