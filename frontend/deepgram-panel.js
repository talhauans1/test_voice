/**
 * Deepgram panel — real-time WebSocket streaming transcription.
 *
 * Session flow:
 *  • User clicks "Start Questions" ONCE.
 *  • _runQuestion(0) is called automatically, then _runQuestion(1..4) after each answer.
 *  • Per question:
 *      1. Clear transcript area.
 *      2. Play question via Deepgram TTS.
 *      3. Open WS proxy, stream 16-bit PCM mic audio.
 *      4. Show LIVE partial text; lock each is_final:true segment.
 *      5. User clicks "Stop Recording" → CloseStream → Deepgram sends Metadata.
 *      6. On Metadata: update metrics, then after 2 s auto-run next question.
 *  • After question 5: show "Session Complete", no more auto-advance.
 */
class DeepgramPanel {
  constructor() {
    this.questions       = [];
    this.currentIndex    = 0;
    this.sessionStarted  = false;
    this.sessionConfs    = [];   // is_final confidences for current question
    this.allConfs        = [];   // per-question avg confidence (running avg)
    this.closeStreamTime = null;

    this.isRecording = false;
    this.ws          = null;
    this.captureCtx  = null;
    this.processor   = null;
    this.micStream   = null;
    this.liveEl      = null;

    // DOM refs
    this.startBtn    = document.getElementById('dg-start-btn');
    this.stopBtn     = document.getElementById('dg-stop-btn');
    this.statusBadge = document.getElementById('dg-status');
    this.questionNum = document.getElementById('dg-question-num');
    this.questionTxt = document.getElementById('dg-question-text');
    this.transcript  = document.getElementById('dg-transcript');
    this.confEl      = document.getElementById('dg-confidence');
    this.apiTimeEl   = document.getElementById('dg-api-time');
    this.avgConfEl   = document.getElementById('dg-avg-confidence');

    // Relabel the start button to communicate the one-click intent
    this.startBtn.textContent = 'Start Questions';

    this.startBtn.addEventListener('click', () => this._beginSession());
    this.stopBtn.addEventListener('click',  () => this._sendCloseStream());

    this._loadQuestions();
  }

  // ── Init ─────────────────────────────────────────────────────

  async _loadQuestions() {
    try {
      const r = await fetch('/api/deepgram/questions');
      this.questions = await r.json();
      this._refreshQuestionDisplay();
    } catch {
      this._appendSystemMsg('Could not load questions from backend.');
    }
  }

  // ── Session entry point (called once) ────────────────────────

  _beginSession() {
    if (this.sessionStarted || !this.questions.length) return;
    this.sessionStarted = true;
    this.startBtn.disabled     = true;
    this.startBtn.style.display = 'none';   // hidden for the rest of the session
    this._runQuestion(0);
  }

  // ── Per-question flow ─────────────────────────────────────────

  async _runQuestion(index) {
    this.currentIndex    = index;
    this.sessionConfs    = [];
    this.liveEl          = null;
    this.closeStreamTime = null;

    // ① Clear the transcript so only this question's answer is visible
    this.transcript.innerHTML = '';

    this._refreshQuestionDisplay();

    // ② Play TTS
    this._setStatus('speaking', 'Speaking...');
    try {
      await this._playTTS(index);
    } catch (err) {
      this._setStatus('error', 'Error');
      this._appendSystemMsg(`TTS error: ${err.message}`);
      return;
    }

    // ③ Start streaming
    try {
      await this._startStreaming();
    } catch (err) {
      this._setStatus('error', 'Error');
      this._appendSystemMsg(`Mic error: ${err.message}`);
    }
  }

  // ── TTS ──────────────────────────────────────────────────────

  _playTTS(index) {
    return new Promise((resolve, reject) => {
      const audio = new Audio(`/api/deepgram/tts/${index}`);
      audio.onended  = resolve;
      audio.onerror  = () => reject(new Error('TTS audio failed to load'));
      audio.play().catch(reject);
    });
  }

  // ── Streaming audio setup ─────────────────────────────────────

  async _startStreaming() {
    try {
      this.micStream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
      });
    } catch {
      throw new Error('Microphone access denied — allow mic permission and retry.');
    }

    const wsProtocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const wsUrl = `${wsProtocol}//${window.location.host}/ws/deepgram`;
    this.ws = new WebSocket(wsUrl);
    this.ws.binaryType = 'arraybuffer';

    this.ws.onopen = () => {
      this.captureCtx = new AudioContext({ sampleRate: 16000 });
      const src = this.captureCtx.createMediaStreamSource(this.micStream);
      this.processor = this.captureCtx.createScriptProcessor(4096, 1, 1);

      this.processor.onaudioprocess = (ev) => {
        if (this.ws?.readyState !== WebSocket.OPEN) return;
        const f32 = ev.inputBuffer.getChannelData(0);
        const i16 = new Int16Array(f32.length);
        for (let i = 0; i < f32.length; i++) {
          const s = Math.max(-1, Math.min(1, f32[i]));
          i16[i] = s < 0 ? s * 0x8000 : s * 0x7FFF;
        }
        this.ws.send(i16.buffer);
      };

      src.connect(this.processor);
      this.processor.connect(this.captureCtx.destination);

      this.isRecording = true;
      this._setStatus('recording', 'Recording...');
      this.stopBtn.disabled      = false;
      this.stopBtn.style.display = '';
    };

    this.ws.onmessage = (ev) => {
      try { this._handleDgMessage(JSON.parse(ev.data)); } catch { /* non-JSON */ }
    };

    this.ws.onerror = () => {
      this._appendSystemMsg('WebSocket error — see console.');
      this._teardown();
    };

    this.ws.onclose = () => {
      if (this.isRecording) this._teardown();
    };
  }

  // ── Stop recording ────────────────────────────────────────────

  _sendCloseStream() {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return;
    this.ws.send(JSON.stringify({ type: 'CloseStream' }));
    this.closeStreamTime = Date.now();
    this._stopMic();
    this.isRecording       = false;
    this.stopBtn.disabled  = true;
    this._setStatus('processing', 'Processing...');
  }

  // ── Handle Deepgram messages ──────────────────────────────────

  _handleDgMessage(msg) {
    if (msg.type === 'Results') {
      const alt     = msg.channel?.alternatives?.[0];
      const text    = alt?.transcript ?? '';
      const conf    = alt?.confidence ?? 0;
      const isFinal = msg.is_final === true;

      if (isFinal && text.trim()) {
        this._lockLiveEl(text, conf);
        this.sessionConfs.push(conf);
        this.confEl.textContent = `${(conf * 100).toFixed(1)}%`;
      } else if (!isFinal && text.trim()) {
        this._updateLiveEl(text);
      }
    }

    if (msg.type === 'Metadata') {
      const processingMs = this.closeStreamTime ? Date.now() - this.closeStreamTime : null;
      if (processingMs !== null) this.apiTimeEl.textContent = `${processingMs} ms`;

      if (this.sessionConfs.length) {
        const sessionAvg  = this.sessionConfs.reduce((a, b) => a + b, 0) / this.sessionConfs.length;
        this.allConfs.push(sessionAvg);
        const runningAvg  = this.allConfs.reduce((a, b) => a + b, 0) / this.allConfs.length;
        this.confEl.textContent    = `${(sessionAvg * 100).toFixed(1)}%`;
        this.avgConfEl.textContent = `${(runningAvg * 100).toFixed(1)}%`;
      }

      this._teardown();
      this._setStatus('done', 'Done');

      const isLast = this.currentIndex >= this.questions.length - 1;

      if (isLast) {
        // All questions answered — show completion message
        setTimeout(() => {
          this._setStatus('idle', 'Session Complete');
          this._appendSystemMsg(
            `All ${this.questions.length} questions complete. ` +
            `Running avg confidence: ${this.avgConfEl.textContent}`
          );
        }, 1500);
      } else {
        // Auto-advance: run next question after a 2-second pause
        setTimeout(() => this._runQuestion(this.currentIndex + 1), 2000);
      }
    }

    if (msg.type === 'Error') {
      this._appendSystemMsg(`Deepgram error: ${msg.description ?? JSON.stringify(msg)}`);
      this._teardown();
      this._setStatus('error', 'Error');
    }
  }

  // ── Transcript DOM helpers ────────────────────────────────────

  _updateLiveEl(text) {
    if (!this.liveEl) {
      this.liveEl = document.createElement('div');
      this.liveEl.className = 'dg-live-entry';
      this.liveEl.innerHTML =
        `<span class="dg-live-badge">Live</span>` +
        `<span class="dg-live-text"></span>`;
      this.transcript.appendChild(this.liveEl);
    }
    this.liveEl.querySelector('.dg-live-text').textContent = text;
    this.transcript.scrollTop = this.transcript.scrollHeight;
  }

  _lockLiveEl(text, conf) {
    const el = this.liveEl || document.createElement('div');
    el.className = 'dg-final-entry';
    el.innerHTML =
      `<span class="dg-final-text">${_esc(text)}</span>` +
      `<span class="meta-badge conf-badge">${(conf * 100).toFixed(1)}%</span>`;
    if (!this.liveEl) this.transcript.appendChild(el);
    this.liveEl = null;
    this.transcript.scrollTop = this.transcript.scrollHeight;
  }

  _appendSystemMsg(text) {
    const el = document.createElement('div');
    el.className = 't-system';
    el.textContent = text;
    this.transcript.appendChild(el);
    this.transcript.scrollTop = this.transcript.scrollHeight;
  }

  // ── Cleanup ───────────────────────────────────────────────────

  _stopMic() {
    if (this.processor) {
      try { this.processor.disconnect(); } catch (_) {}
      this.processor = null;
    }
    if (this.captureCtx) {
      this.captureCtx.close().catch(() => {});
      this.captureCtx = null;
    }
    if (this.micStream) {
      this.micStream.getTracks().forEach(t => t.stop());
      this.micStream = null;
    }
  }

  _teardown() {
    this._stopMic();
    this.isRecording           = false;
    this.stopBtn.disabled      = true;
    this.stopBtn.style.display = 'none';
    if (this.ws) {
      try { this.ws.close(); } catch (_) {}
      this.ws = null;
    }
    if (this.liveEl) {
      this.liveEl.remove();
      this.liveEl = null;
    }
  }

  // ── UI helpers ────────────────────────────────────────────────

  _setStatus(cls, text) {
    this.statusBadge.className   = `status-badge status-${cls}`;
    this.statusBadge.textContent = text;
  }

  _refreshQuestionDisplay() {
    const n     = this.currentIndex + 1;
    const total = this.questions.length;
    this.questionNum.textContent = `Question ${n} of ${total}`;
    this.questionTxt.textContent = this.questions[this.currentIndex] || '';
  }
}

function _esc(str) {
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}
