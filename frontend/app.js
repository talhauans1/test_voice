document.addEventListener('DOMContentLoaded', () => {
  // Instantiate both panels — they manage their own DOM and state
  window.elPanel = new ElevenLabsPanel();
  window.dgPanel = new DeepgramPanel();

  // Check for mic permissions and show a warning if denied
  if (navigator.permissions) {
    navigator.permissions.query({ name: 'microphone' }).then((result) => {
      if (result.state === 'denied') {
        document.getElementById('mic-warning').style.display = 'block';
      }
      result.onchange = () => {
        document.getElementById('mic-warning').style.display =
          result.state === 'denied' ? 'block' : 'none';
      };
    }).catch(() => {});
  }
});
