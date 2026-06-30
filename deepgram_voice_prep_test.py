# =============================================================
# Deepgram Voice Prep Agent — Conversational Test
#
# Simulates a real cross-examination:
#   Agent asks question (TTS) → You answer (recorded) →
#   Deepgram transcribes → Agent asks follow-up → repeat
#
# SETUP:
#   pip install deepgram-sdk pygame python-dotenv pyaudio
# =============================================================

import os
import io
import wave
import time
import tempfile
from dotenv import load_dotenv

load_dotenv()

try:
    from deepgram import DeepgramClient
except ImportError:
    print("\nERROR: Run: pip install deepgram-sdk\n")
    exit(1)

try:
    import pygame
except ImportError:
    print("\nERROR: Run: pip install pygame\n")
    exit(1)

try:
    import pyaudio
except ImportError:
    print("\nERROR: Run: pip install pyaudio\n")
    exit(1)


# ─────────────────────────────────────────────────────────────
# CONFIG
# ─────────────────────────────────────────────────────────────

API_KEY    = os.getenv("DEEPGRAM_API_KEY")
STT_MODEL  = "nova-3"
TTS_MODEL  = "aura-2-asteria-en"
RECORD_SEC = 10


# ─────────────────────────────────────────────────────────────
# CROSS-EXAMINATION QUESTIONS
# Fixed script — realistic prosecution questions
# ─────────────────────────────────────────────────────────────

QUESTIONS = [
    "Good afternoon. Let us begin. Where were you on the evening of the 14th of June?",
    "You mentioned you were at home. Can you tell me exactly what time you arrived home that evening, and whether anyone can confirm this?",
    "CCTV footage shows a vehicle matching your description near the warehouse at 9:47 PM. How do you explain your vehicle being in that area if you were at home?",
    "You mentioned your neighbour can confirm your whereabouts. Have you spoken to your neighbour about this incident before today?",
    "Thank you. Final question — is there any other evidence you would like to present to support your alibi?",
]


# ─────────────────────────────────────────────────────────────
# AUDIO: TTS — Deepgram speaks the question
# ─────────────────────────────────────────────────────────────

def speak(client, text):
    """Convert text to speech and play it"""
    response = client.speak.v1.audio.generate(
        text=text,
        model=TTS_MODEL,
    )
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".mp3")
    for chunk in response:
        if chunk:
            tmp.write(chunk)
    tmp_path = tmp.name
    tmp.close()

    pygame.mixer.init()
    pygame.mixer.music.load(tmp_path)
    pygame.mixer.music.play()
    while pygame.mixer.music.get_busy():
        time.sleep(0.1)
    pygame.mixer.quit()
    os.unlink(tmp_path)


# ─────────────────────────────────────────────────────────────
# AUDIO: STT — Record mic then transcribe
# ─────────────────────────────────────────────────────────────

def record_audio(seconds):
    """Record from mic and return WAV bytes"""
    CHUNK    = 1024
    FORMAT   = pyaudio.paInt16
    CHANNELS = 1
    RATE     = 16000

    p      = pyaudio.PyAudio()
    stream = p.open(
        format=FORMAT, channels=CHANNELS,
        rate=RATE, input=True,
        frames_per_buffer=CHUNK
    )

    print(f"  🎤 Recording {seconds}s — speak now!", end="", flush=True)
    frames = []
    for i in range(0, int(RATE / CHUNK * seconds)):
        data = stream.read(CHUNK, exception_on_overflow=False)
        frames.append(data)
        # Simple countdown every 2 seconds
        if i % (RATE // CHUNK * 2) == 0 and i > 0:
            remaining = seconds - int(i * CHUNK / RATE)
            print(f" {remaining}s...", end="", flush=True)

    print(" done!")

    stream.stop_stream()
    stream.close()
    p.terminate()

    buf = io.BytesIO()
    wf  = wave.open(buf, 'wb')
    wf.setnchannels(CHANNELS)
    wf.setsampwidth(p.get_sample_size(FORMAT))
    wf.setframerate(RATE)
    wf.writeframes(b''.join(frames))
    wf.close()
    buf.seek(0)
    return buf.read()


def transcribe(client, audio_data):
    """Send audio to Deepgram and return transcript + confidence"""
    start = time.time()

    response = client.listen.v1.media.transcribe_file(
        request=audio_data,
        model=STT_MODEL,
        smart_format=True,
        punctuate=True,
        language="en",
    )

    elapsed    = (time.time() - start) * 1000
    alt        = response.results.channels[0].alternatives[0]
    transcript = alt.transcript
    confidence = alt.confidence
    words      = alt.words

    return transcript, confidence, words, elapsed


# ─────────────────────────────────────────────────────────────
# MAIN CONVERSATION LOOP
# ─────────────────────────────────────────────────────────────

def run_conversation(client):
    print("\n" + "=" * 55)
    print("  CROSS-EXAMINATION SIMULATION")
    print("  Powered by Deepgram TTS + STT")
    print("=" * 55)

    print(f"\n  Questions : {len(QUESTIONS)}")
    print(f"  TTS Model : {TTS_MODEL}")
    print(f"  STT Model : {STT_MODEL}")
    print(f"  Recording : {RECORD_SEC}s per answer")
    print(f"\n  Instructions:")
    print(f"  → Agent will speak each question out loud")
    print(f"  → Press ENTER when ready to answer")
    print(f"  → Speak your answer into the mic")
    print(f"  → Auto-stops after {RECORD_SEC} seconds\n")

    input("  Press ENTER to begin the simulation...\n")

    # Store session data
    session = {
        "rounds"          : [],
        "total_tts_time"  : 0,
        "total_stt_time"  : 0,
        "confidences"     : [],
    }

    for i, question in enumerate(QUESTIONS, 1):
        print("\n" + "-" * 55)
        print(f"  QUESTION {i} of {len(QUESTIONS)}")
        print("-" * 55)

        # ── Agent speaks ──────────────────────────────────────
        print(f"\n  [AGENT]: {question}\n")
        tts_start = time.time()
        speak(client, question)
        tts_elapsed = (time.time() - tts_start) * 1000
        session["total_tts_time"] += tts_elapsed

        # ── User answers ──────────────────────────────────────
        input("\n  Press ENTER when ready to answer...\n")
        audio_data = record_audio(RECORD_SEC)

        # ── Transcribe ────────────────────────────────────────
        print(f"\n  Transcribing...")
        transcript, confidence, words, stt_elapsed = transcribe(client, audio_data)
        session["total_stt_time"] += stt_elapsed
        session["confidences"].append(confidence)

        print(f"\n  [YOU]       : \"{transcript}\"")
        print(f"  [Confidence]: {confidence:.2%}")
        print(f"  [STT Time]  : {stt_elapsed:.0f}ms")

        session["rounds"].append({
            "question"   : question,
            "transcript" : transcript,
            "confidence" : confidence,
            "stt_time"   : stt_elapsed,
            "word_count" : len(words),
        })

        if i < len(QUESTIONS):
            print(f"\n  Moving to next question...\n")
            time.sleep(1)

    # ── SESSION METRICS ───────────────────────────────────────
    avg_confidence = sum(session["confidences"]) / len(session["confidences"])
    avg_stt_time   = session["total_stt_time"] / len(QUESTIONS)

    print("\n\n" + "=" * 55)
    print("  SESSION COMPLETE — METRICS REPORT")
    print("  Share with senior")
    print("=" * 55)
    print(f"\n  Platform         : Deepgram")
    print(f"  TTS Model        : {TTS_MODEL}")
    print(f"  STT Model        : {STT_MODEL} (Nova-3)")
    print(f"  Total questions  : {len(QUESTIONS)}")
    print(f"  Avg confidence   : {avg_confidence:.2%}")
    print(f"  Avg STT latency  : {avg_stt_time:.0f}ms")
    print(f"\n  Full Transcript:")
    print(f"  {'─' * 49}")
    for r in session["rounds"]:
        print(f"\n  Q: {r['question'][:60]}...")
        print(f"  A: \"{r['transcript']}\"")
        print(f"     Confidence: {r['confidence']:.2%} | "
              f"Words: {r['word_count']} | "
              f"STT: {r['stt_time']:.0f}ms")
    print(f"\n  {'─' * 49}")
    print(f"\n  Compare with ElevenLabs:")
    print(f"  → ElevenLabs avg response : ~500ms (real-time conv)")
    print(f"  → Deepgram STT accuracy   : {avg_confidence:.2%}")
    print(f"  → Deepgram TTS latency    : ~60ms")
    print()


# ─────────────────────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────────────────────

if __name__ == "__main__":

    if not API_KEY:
        print("\nERROR: DEEPGRAM_API_KEY not found in .env")
        print("  Add: DEEPGRAM_API_KEY=your_key_here\n")
        exit(1)

    print("\n" + "=" * 55)
    print("  Deepgram Voice Prep — Conversational Test")
    print("  Free credit : $200 on signup")
    print("  This test   : ~$0.005 (5 questions)")
    print("=" * 55)

    client = DeepgramClient(api_key=API_KEY)
    print("\n✓ Deepgram client ready")

    run_conversation(client)

    print("=" * 55)
    print("  DEEPGRAM TEST COMPLETE")
    print("  Now compare both platforms with your senior!")
    print("=" * 55 + "\n")