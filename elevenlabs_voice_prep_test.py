# =============================================================
# ElevenLabs Voice Prep Agent — Python Test Script
# =============================================================

import os
import time
import tempfile
from dotenv import load_dotenv

load_dotenv()

try:
    from elevenlabs import ElevenLabs
    from elevenlabs.conversational_ai.conversation import Conversation
    from elevenlabs.conversational_ai.default_audio_interface import DefaultAudioInterface
except ImportError:
    print("\nERROR: Run: pip install elevenlabs\n")
    exit(1)

try:
    import pygame
except ImportError:
    print("\nERROR: Run: pip install pygame\n")
    exit(1)


# ─────────────────────────────────────────────────────────────
# CONFIG
# ─────────────────────────────────────────────────────────────

API_KEY   = os.getenv("ELEVENLABS_API_KEY")
VOICE_ID  = os.getenv("ELEVENLABS_VOICE_ID", "JBFqnCBsd6RMkjVDRZzb")
MODEL_ID  = os.getenv("ELEVENLABS_MODEL_ID", "eleven_flash_v2_5")
MAX_TURNS = int(os.getenv("MAX_TURNS", "3"))


# ─────────────────────────────────────────────────────────────
# SYSTEM PROMPT
# ─────────────────────────────────────────────────────────────

SYSTEM_PROMPT = """
You are helping a defendant prepare for court by simulating 
a prosecution cross-examination.

Your role: Act as the prosecution lawyer.

Rules:
- Ask ONE short question at a time. Be direct and firm.
- After the defendant answers, follow up based on their response.
- Cover: alibi, timeline, evidence, witness accounts.
- Stay neutral — not aggressive, not friendly.
- Do NOT give legal advice. Stay in character.
- After exactly 3 questions, end with a short performance summary:
  what they did well and what needs improvement.
"""

FIRST_MESSAGE = (
    "Good afternoon. I will ask you three questions as part of "
    "your court preparation. Please answer clearly and briefly. "
    "First question: Where were you on the evening of the 14th?"
)


# ─────────────────────────────────────────────────────────────
# AUDIO PLAYER
# ─────────────────────────────────────────────────────────────

def play_audio(audio_generator):
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".mp3")
    for chunk in audio_generator:
        tmp.write(chunk)
    tmp_name = tmp.name
    tmp.close()

    pygame.mixer.init()
    pygame.mixer.music.load(tmp_name)
    pygame.mixer.music.play()

    while pygame.mixer.music.get_busy():
        time.sleep(0.1)

    pygame.mixer.quit()
    os.unlink(tmp_name)


# ─────────────────────────────────────────────────────────────
# PART 1: TTS TEST
# ─────────────────────────────────────────────────────────────

def test_tts(client):
    print("\n" + "=" * 55)
    print("  PART 1: TTS TEST")
    print("=" * 55)

    sample_question = (
        "You stated you were at home that evening. "
        "However, CCTV footage places your vehicle near the scene. "
        "Can you explain this?"
    )

    char_count  = len(sample_question)
    credits_est = char_count * 0.5

    print(f"\n  Text    : \"{sample_question}\"")
    print(f"  Chars   : {char_count}")
    print(f"  Credits : ~{credits_est:.0f} (of your 10,000 free)")
    print(f"  Model   : {MODEL_ID} (75ms latency)")
    print("\n  Generating speech...")

    # Measure TTS generation latency
    tts_start = time.time()
    audio_chunks = list(client.text_to_speech.convert(
        text=sample_question,
        voice_id=VOICE_ID,
        model_id=MODEL_ID,
        output_format="mp3_44100_128"
    ))
    tts_latency = (time.time() - tts_start) * 1000

    # Measure playback duration
    play_start = time.time()
    play_audio(iter(audio_chunks))
    play_duration = (time.time() - play_start) * 1000

    print(f"\n  TTS generation latency : {tts_latency:.0f}ms")
    print(f"  Audio playback time    : {play_duration:.0f}ms")
    print(f"  Total time to hear it  : {tts_latency + play_duration:.0f}ms")

    print("\n✓ TTS test done.")
    print("  → Voice natural and professional?")
    print("  → Tone firm but neutral?")
    print("  → Speed comfortable?\n")


# ─────────────────────────────────────────────────────────────
# PART 2A: CREATE AGENT
# ─────────────────────────────────────────────────────────────

def create_agent(client):
    print("\n" + "=" * 55)
    print("  PART 2A: CREATING AGENT")
    print("=" * 55)
    print("\n  Creating mock prosecutor agent...\n")

    agent = client.conversational_ai.agents.create(
        name="VoicePrepAgent_MockProsecutor_Test",
        conversation_config={
            "agent": {
                "prompt": {
                    "prompt": SYSTEM_PROMPT,
                    "llm": "gpt-4o",
                    "first_message": FIRST_MESSAGE
                },
                "language": "en"
            },
            "tts": {
                "model_id": "eleven_flash_v2",
                "voice_id": VOICE_ID
            }
        }
    )

    print(f"  ✓ Agent created! ID: {agent.agent_id}")
    print(f"\n  Save in .env: AGENT_ID={agent.agent_id}\n")
    return agent.agent_id


# ─────────────────────────────────────────────────────────────
# PART 2B: CONVERSATION TEST
# ─────────────────────────────────────────────────────────────

def test_conversation(client, agent_id):
    print("\n" + "=" * 55)
    print("  PART 2B: FULL CONVERSATION TEST")
    print("=" * 55)
    print(f"\n  Turns    : {MAX_TURNS} (auto-stops after this)")
    print(f"  Agent ID : {agent_id}")
    print(f"\n  1. Agent speaks — listen")
    print(f"  2. You speak your answer into mic")
    print(f"  3. Auto-stops after {MAX_TURNS} agent turns\n")

    input("  Press ENTER to start...\n")

    # Metrics
    metrics = {
        "session_start"  : time.time(),
        "turn_times"     : [],
        "last_user_time" : None,
        "agent_turns"    : 0,
        "user_turns"     : 0,
        "transcripts"    : []
    }

    # Use list so inner functions can reassign
    conv_holder = [None]

    def on_agent_response(response):
        metrics["agent_turns"] += 1
        now = time.time()

        if metrics["last_user_time"]:
            rt = (now - metrics["last_user_time"]) * 1000
            metrics["turn_times"].append(rt)
            print(f"\n  [AGENT — Turn {metrics['agent_turns']}] ({rt:.0f}ms response time)")
        else:
            print(f"\n  [AGENT — Turn {metrics['agent_turns']}]")

        print(f"  {response}")
        metrics["transcripts"].append(f"AGENT T{metrics['agent_turns']}: {response}")

        # Auto-stop after MAX_TURNS
        if metrics["agent_turns"] >= MAX_TURNS:
            print(f"\n  ── {MAX_TURNS} turns done. Ending session... ──\n")
            if conv_holder[0]:
                try:
                    conv_holder[0].end_session()
                except Exception:
                    pass

    def on_user_transcript(transcript):
        metrics["user_turns"] += 1
        metrics["last_user_time"] = time.time()
        print(f"  [YOU   — Turn {metrics['user_turns']}]: {transcript}")
        metrics["transcripts"].append(f"YOU   T{metrics['user_turns']}: {transcript}")

    conv = Conversation(
        client=client,
        agent_id=agent_id,
        requires_auth=False,
        audio_interface=DefaultAudioInterface(),
        callback_agent_response=on_agent_response,
        callback_user_transcript=on_user_transcript,
    )
    conv_holder[0] = conv

    print("  Session started — agent will speak first...\n")
    conv.start_session()

    try:
        conv.wait_for_session_end()
    except KeyboardInterrupt:
        print("\n  Stopping...")
        try:
            conv.end_session()
        except Exception:
            pass

    # ── METRICS REPORT ───────────────────────────────────────
    duration   = time.time() - metrics["session_start"]
    avg_lat    = sum(metrics["turn_times"]) / len(metrics["turn_times"]) if metrics["turn_times"] else 0

    print("\n" + "=" * 55)
    print("  SESSION METRICS — Share with senior")
    print("=" * 55)
    print(f"  Total session time    : {duration:.1f}s")
    print(f"  Agent turns           : {metrics['agent_turns']}")
    print(f"  User turns            : {metrics['user_turns']}")
    print(f"  Avg response latency  : {avg_lat:.0f}ms")
    if metrics["turn_times"]:
        print(f"  Fastest response      : {min(metrics['turn_times']):.0f}ms")
        print(f"  Slowest response      : {max(metrics['turn_times']):.0f}ms")
    print(f"\n  Full transcript:")
    for line in metrics["transcripts"]:
        print(f"    {line}")
    print()


# ─────────────────────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────────────────────

if __name__ == "__main__":

    if not API_KEY:
        print("\nERROR: ELEVENLABS_API_KEY not found in .env\n")
        exit(1)

    print("\n" + "=" * 55)
    print("  ElevenLabs Voice Prep Agent — Test Script")
    print("  Free tier budget : 10,000 credits/month")
    print("  This test uses   : ~1,500 credits total")
    print("=" * 55)

    client = ElevenLabs(api_key=API_KEY)
    print("\n✓ ElevenLabs client ready")

    test_tts(client)

    go = input("  Continue to Part 2 (Full Conversation)? [y/n]: ").strip().lower()
    if go != "y":
        print("\n  Stopped after Part 1.\n")
        exit(0)

    agent_id = os.getenv("AGENT_ID")
    if agent_id:
        print(f"\n  Using saved Agent ID: {agent_id}")
    else:
        agent_id = create_agent(client)

    test_conversation(client, agent_id)

    print("=" * 55)
    print("  ALL TESTS COMPLETE")
    print("  Next: Deepgram test → compare → decide")
    print("=" * 55 + "\n")