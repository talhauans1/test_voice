/**
 * ElevenLabs Conversational AI panel.
 * Connects directly to ElevenLabs WebSocket via a signed URL obtained from the backend.
 * Streams 16-bit PCM from the mic; plays back PCM audio from the agent.
 */
class ElevenLabsPanel {
  constructor() {
    this.ws = null;
    this.captureCtx = null;
    this.playbackCtx = null;
    this.processor = null;
    this.stream = null;
    this.nextPlayTime = 0;
    this.outputSampleRate = 16000;

    this.agentTurnCount = 0;
    this.turnLatencies = [];
    this.lastUserTranscriptTime = null;
    this.isRunning = false;
    this.isStopping = false;

    // DOM refs
    this.startBtn     = document.getElementById('el-start-btn');
    this.stopBtn      = document.getElementById('el-stop-btn');
    this.statusBadge  = document.getElementById('el-status');
    this.transcript   = document.getElementById('el-transcript');
    this.turnsEl      = document.getElementById('el-turns');
    this.avgLatEl     = document.getElementById('el-avg-latency');
    this.latencyList  = document.getElementById('el-latency-list');
    this.summaryBox   = document.getElementById('el-summary');

    this.startBtn.addEventListener('click', () => this.start());
    this.stopBtn.addEventListener('click',  () => this.stop());
  }

  // ── Public ──────────────────────────────────────────────────

  async start() {
    if (this.isRunning) return;

    this._resetUI();
    this._setStatus('connecting', 'Connecting...');
    this.startBtn.disabled = true;
    this.stopBtn.disabled  = false;

    try {
      // 1. Get signed URL from backend (keeps API key server-side)
      const resp = await fetch('/api/elevenlabs/signed-url');
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({ detail: resp.statusText }));
        throw new Error(err.detail || 'Failed to get signed URL');
      }
      const { signed_url } = await resp.json();

      // 2. Setup mic capture at 16 kHz
      this.stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
      });

      this.captureCtx = new AudioContext({ sampleRate: 16000 });
      const source = this.captureCtx.createMediaStreamSource(this.stream);
      this.processor = this.captureCtx.createScriptProcessor(4096, 1, 1);

      this.processor.onaudioprocess = (e) => {
        if (this.ws?.readyState !== WebSocket.OPEN) return;
        const f32 = e.inputBuffer.getChannelData(0);
        const i16 = new Int16Array(f32.length);
        for (let i = 0; i < f32.length; i++) {
          const clamped = Math.max(-1, Math.min(1, f32[i]));
          i16[i] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7FFF;
        }
        this.ws.send(JSON.stringify({ user_audio_chunk: _bufToBase64(i16.buffer) }));
      };

      source.connect(this.processor);
      this.processor.connect(this.captureCtx.destination);

      // 3. Setup playback context (native rate; AudioBuffers specify their own rate)
      this.playbackCtx = new AudioContext();
      this.nextPlayTime = this.playbackCtx.currentTime;

      // 4. Open WebSocket to ElevenLabs
      this.ws = new WebSocket(signed_url);
      this.ws.onopen    = () => this._onOpen();
      this.ws.onmessage = (e) => this._onMessage(JSON.parse(e.data));
      this.ws.onerror   = (e) => this._onError(e);
      this.ws.onclose   = ()  => this._onClose();

      this.isRunning = true;
    } catch (err) {
      this._setStatus('error', 'Error');
      this._showError(err.message);
      this._cleanup();
      this.startBtn.disabled = false;
      this.stopBtn.disabled  = true;
    }
  }

  stop() {
    if (this.isStopping) return;
    this.isStopping = true;
    if (this.ws) this.ws.close();
    else this._cleanup();
  }

  // ── WebSocket handlers ───────────────────────────────────────

  _onOpen() {
    this._setStatus('active', 'Listening...');
    this._addTranscriptItem('system', 'Session started — agent will speak first.');
  }

  _onMessage(msg) {
    switch (msg.type) {
      case 'conversation_initiation_metadata': {
        const meta = msg.conversation_initiation_metadata_event || {};
        const fmt  = meta.agent_output_audio_format || 'pcm_16000';
        const m    = fmt.match(/pcm_(\d+)/);
        if (m) this.outputSampleRate = parseInt(m[1], 10);
        break;
      }

      case 'audio': {
        const b64 = (msg.audio_event || {}).audio_base_64;
        if (b64) this._enqueueAudio(b64);
        break;
      }

      case 'agent_response': {
        const text = (msg.agent_response_event || {}).agent_response || '';
        if (!text) break;

        if (this.lastUserTranscriptTime !== null) {
          const lat = Date.now() - this.lastUserTranscriptTime;
          this.turnLatencies.push(lat);
          this.lastUserTranscriptTime = null;
          this._appendLatency(lat);
        }

        this.agentTurnCount++;
        this._addTranscriptItem('agent', text);
        this._updateMetrics();

        if (this.agentTurnCount >= 6) {
          this._addTranscriptItem('system', 'Session complete (6 turns).');
          this._setSummary(text);
          setTimeout(() => this.stop(), 3000);
        }
        break;
      }

      case 'user_transcript': {
        const text = (msg.user_transcription_event || {}).user_transcript || '';
        if (text.trim()) {
          this.lastUserTranscriptTime = Date.now();
          this._addTranscriptItem('user', text);
        }
        break;
      }

      case 'ping': {
        const id = (msg.ping_event || {}).event_id;
        if (this.ws?.readyState === WebSocket.OPEN) {
          this.ws.send(JSON.stringify({ type: 'pong', event_id: id }));
        }
        break;
      }

      case 'conversation_ended':
        this.stop();
        break;
    }
  }

  _onError(e) {
    this._showError('WebSocket error — check console.');
    console.error('ElevenLabs WS error:', e);
  }

  _onClose() {
    this._cleanup();
    this._setStatus('idle', 'Idle');
    this.startBtn.disabled = false;
    this.stopBtn.disabled  = true;
    this.isRunning  = false;
    this.isStopping = false;
    if (this.agentTurnCount === 0) {
      this._addTranscriptItem('system', 'Session ended.');
    }
  }

  // ── Audio ────────────────────────────────────────────────────

  _enqueueAudio(base64) {
    const binary = atob(base64);
    const bytes  = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);

    const i16   = new Int16Array(bytes.buffer);
    const f32   = new Float32Array(i16.length);
    for (let i = 0; i < i16.length; i++) f32[i] = i16[i] / 32768.0;

    const buf = this.playbackCtx.createBuffer(1, f32.length, this.outputSampleRate);
    buf.getChannelData(0).set(f32);

    const src = this.playbackCtx.createBufferSource();
    src.buffer = buf;
    src.connect(this.playbackCtx.destination);

    const now = this.playbackCtx.currentTime;
    if (this.nextPlayTime < now) this.nextPlayTime = now;
    src.start(this.nextPlayTime);
    this.nextPlayTime += buf.duration;
  }

  // ── UI ───────────────────────────────────────────────────────

  _setStatus(cls, text) {
    this.statusBadge.className = `status-badge status-${cls}`;
    this.statusBadge.textContent = text;
  }

  _addTranscriptItem(role, text) {
    const wrap = document.createElement('div');
    wrap.className = `transcript-item transcript-${role}`;
    const label = { agent: 'Agent', user: 'You', system: '' }[role] || role;
    wrap.innerHTML = label
      ? `<span class="t-label">${label}</span><span class="t-text">${_esc(text)}</span>`
      : `<span class="t-system">${_esc(text)}</span>`;
    this.transcript.appendChild(wrap);
    this.transcript.scrollTop = this.transcript.scrollHeight;
  }

  _appendLatency(ms) {
    const el = document.createElement('div');
    el.className = 'latency-entry';
    el.textContent = `Turn ${this.agentTurnCount}: ${ms} ms`;
    this.latencyList.appendChild(el);
  }

  _updateMetrics() {
    this.turnsEl.textContent = `${this.agentTurnCount} / 6`;
    if (this.turnLatencies.length) {
      const avg = Math.round(
        this.turnLatencies.reduce((a, b) => a + b, 0) / this.turnLatencies.length
      );
      this.avgLatEl.textContent = `${avg} ms`;
    }
  }

  _setSummary(text) {
    this.summaryBox.style.display = 'block';
    this.summaryBox.querySelector('.summary-text').textContent = text;
  }

  _showError(msg) {
    this._addTranscriptItem('system', `Error: ${msg}`);
    this._setStatus('error', 'Error');
  }

  _resetUI() {
    this.transcript.innerHTML  = '';
    this.latencyList.innerHTML = '';
    this.summaryBox.style.display = 'none';
    this.agentTurnCount = 0;
    this.turnLatencies  = [];
    this.lastUserTranscriptTime = null;
    this.turnsEl.textContent  = '0 / 6';
    this.avgLatEl.textContent = '—';
  }

  _cleanup() {
    if (this.processor) {
      try { this.processor.disconnect(); } catch (_) {}
      this.processor = null;
    }
    if (this.captureCtx) {
      this.captureCtx.close().catch(() => {});
      this.captureCtx = null;
    }
    if (this.playbackCtx) {
      this.playbackCtx.close().catch(() => {});
      this.playbackCtx = null;
    }
    if (this.stream) {
      this.stream.getTracks().forEach(t => t.stop());
      this.stream = null;
    }
    if (this.ws) {
      try { this.ws.close(); } catch (_) {}
      this.ws = null;
    }
  }
}

// ── Helpers ──────────────────────────────────────────────────

function _bufToBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  let binary  = '';
  for (let i = 0; i < bytes.byteLength; i++) binary += String.fromCharCode(bytes[i]);
  return btoa(binary);
}

function _esc(str) {
  return str
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}
