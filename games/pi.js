// Saves a game session on the Pi. The readings come from serve.py's own memory; the page
// only sends its events and the game's time range, so a stalled stream can't leave gaps.
let piOffset = null, piSeen = 0, piLastT = 0;   // offset: performance.now() - server stream ms

// call with every stream frame: the promptest frame gives the best estimate of the offset
function piClock(t) {
  const at = performance.now(), off = at - t * 1000;
  const restarted = t < piLastT - 120;          // serve.py's clock started over
  piOffset = piOffset === null || restarted ? off : Math.min(off, piOffset + (at - piSeen) * 1e-4);
  piSeen = at; piLastT = restarted ? t : Math.max(t, piLastT);
}

// t0: performance.now() at game start; notes: [startMs, endMs, text] relative to t0
async function piSave(game, t0, notes, status, button, end = performance.now()) {
  const fail = why => { status.textContent = `Not saved: ${why}`; if (button) button.hidden = false; };
  if (piOffset === null) return fail('no meter readings.');
  const body = JSON.stringify({ game, start: (t0 - piOffset) / 1000, end: (end - piOffset) / 1000, notes });
  if (button) button.hidden = true;
  status.textContent = 'Saving on the Pi…';
  for (let i = 0; i < 20; i++) {
    try {
      const r = await fetch('/games/save', { method: 'POST', body, signal: AbortSignal.timeout(15000) });
      const res = await r.json();
      if (!r.ok) return fail(res.error);
      status.textContent = `Saved on the Pi: ${res.saved} (${res.samples} samples, ${res.open} open)`;
      return res;
    } catch { await new Promise(done => setTimeout(done, 3000)); }   // connection down: try again
  }
  fail('could not reach the Pi.');
}
