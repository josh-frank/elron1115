// elron1115 audio: record the mic with faint time markers mixed in, and find them again.
// Marker = 1.5 s sync + 56 bits x 0.15 s of keyed noise, 1.8-3.6 kHz (~9.9 s), every 15 s.
// Payload: tone-file time (0.1 s, 24 bits) | reading (uS x 100, 16 bits) | CRC-16.
const ElronAudio = (() => {
  const SR = 16000, SYNC = 24000, BIT = 2400, BITS = 56, LEN = SYNC + BITS * BIT;
  const EVERY_S = 15, LEVEL = 0.003 /* RMS, about -50 dBFS */, N = 65536;

  function fft(re, im, inv) {
    const n = re.length;
    for (let i = 1, j = 0; i < n; i++) {
      let b = n >> 1;
      for (; j & b; b >>= 1) j ^= b;
      j |= b;
      if (i < j) { let t = re[i]; re[i] = re[j]; re[j] = t; t = im[i]; im[i] = im[j]; im[j] = t; }
    }
    for (let len = 2; len <= n; len <<= 1) {
      const a = (inv ? 2 : -2) * Math.PI / len;
      for (let k = 0; k < len / 2; k++) {
        const c = Math.cos(a * k), s = Math.sin(a * k);
        for (let i = k; i < n; i += len) {
          const j = i + len / 2, x = re[j] * c - im[j] * s, y = re[j] * s + im[j] * c;
          re[j] = re[i] - x; im[j] = im[i] - y; re[i] += x; im[i] += y;
        }
      }
    }
  }
  const inBand = k => { const f = Math.min(k, N - k) * SR / N; return f >= 1800 && f <= 3600; };

  let pnCache;
  function pn() {                       // fixed pseudo-random carrier: never change the seed
    if (pnCache) return pnCache;
    const out = new Float32Array(LEN);
    let s = 0x1115;
    for (let at = 0; at < LEN; at += N) {
      const re = new Float64Array(N), im = new Float64Array(N);
      for (let i = 0; i < N; i++) { s ^= s << 13; s ^= s >>> 17; s ^= s << 5; re[i] = s & 1 ? 1 : -1; }
      fft(re, im);
      for (let k = 0; k < N; k++) if (!inBand(k)) re[k] = im[k] = 0;
      fft(re, im, true);
      let e = 0;
      for (let i = 0; i < N; i++) e += re[i] * re[i];
      for (let i = 0; i < N && at + i < LEN; i++) out[at + i] = re[i] / Math.sqrt(e / N);
    }
    return (pnCache = out);
  }

  function crc16(bytes) {
    let c = 0xffff;
    for (const b of bytes) {
      c ^= b << 8;
      for (let i = 0; i < 8; i++) c = (c & 0x8000 ? (c << 1) ^ 0x1021 : c << 1) & 0xffff;
    }
    return c;
  }
  const value = g => Math.round(g * 100) & 0xffff;

  function marker(tMs, g) {
    const d = Math.round(tMs / 100), v = value(g);
    const bytes = [d >> 16 & 255, d >> 8 & 255, d & 255, v >> 8, v & 255], c = crc16(bytes);
    bytes.push(c >> 8, c & 255);
    const p = pn(), out = new Float32Array(LEN);
    for (let i = 0; i < LEN; i++) {
      const b = i < SYNC ? -1 : (i - SYNC) / BIT | 0;
      const sign = b >= 0 && (bytes[b >> 3] >> (7 - b % 8) & 1) ? -1 : 1;
      const edge = Math.min(1, i / 800, (LEN - i) / 800);
      out[i] = LEVEL * edge * sign * p[i];
    }
    return out;
  }

  // bits after a sync hit; retries the weakest ones if the CRC fails
  function read(x, at) {
    const p = pn(), soft = [];
    for (let b = 0; b < BITS; b++) {
      let s = 0, e = 1e-20;
      for (let i = SYNC + b * BIT; i < SYNC + (b + 1) * BIT; i++) { s += x[at + i] * p[i]; e += x[at + i] ** 2; }
      soft.push(s / Math.sqrt(e));
    }
    const weak = soft.map((s, i) => [Math.abs(s), i]).sort((a, b) => a[0] - b[0]).slice(0, 8).map(w => w[1]);
    const tries = [[]];
    weak.forEach((a, i) => { tries.push([a]); weak.slice(i + 1).forEach(b => tries.push([a, b])); });
    for (const flip of tries) {
      const y = new Array(7).fill(0);
      soft.forEach((s, b) => { if ((s < 0) !== flip.includes(b)) y[b >> 3] |= 128 >> (b % 8); });
      if (crc16(y.slice(0, 5)) === (y[5] << 8 | y[6]))
        return { pos: at / SR, tMs: (y[0] << 16 | y[1] << 8 | y[2]) * 100, v: y[3] << 8 | y[4] };
    }
    return null;
  }

  // x: mono Float32Array at 16 kHz -> [{pos (s in the audio), tMs, v}]
  async function find(x, progress) {
    const p = pn(), tr = new Float64Array(N), ti = new Float64Array(N);
    tr.set(p.subarray(0, SYNC));
    const tNorm = Math.sqrt(tr.reduce((a, v) => a + v * v, 0));
    fft(tr, ti);
    const hits = [], step = N - SYNC + 1;
    for (let at = 0; at + LEN <= x.length; at += step) {
      const re = new Float64Array(N), im = new Float64Array(N);
      re.set(x.subarray(at, at + N));
      fft(re, im);
      // one inverse FFT gives both: real = correlation, imag = band-passed audio
      for (let k = 0; k < N; k++) {
        const a = re[k], b = im[k], m = inBand(k) ? 1 : 0;
        re[k] = a * tr[k] + b * ti[k] - b * m;
        im[k] = b * tr[k] - a * ti[k] + a * m;
      }
      fft(re, im, true);
      let e = 0;
      for (let i = 0; i < SYNC; i++) e += (im[i] / N) ** 2;
      for (let i = 0; i < step && at + i + LEN <= x.length; i++) {
        const rho = re[i] / N / (tNorm * Math.sqrt(Math.max(e, 1e-20)));
        if (rho > 0.07) {
          const last = hits[hits.length - 1], hit = { at: at + i, rho };
          if (!last || hit.at - last.at > SR) hits.push(hit);
          else if (rho > last.rho) Object.assign(last, hit);
        }
        e += (im[i + SYNC] / N) ** 2 - (im[i] / N) ** 2;
      }
      if (progress) progress(at / x.length);
      await new Promise(r => setTimeout(r));
    }
    return hits.map(h => read(x, h.at)).filter(Boolean);
  }

  // match markers to a parsed .srt ([{t_ms, us}]) -> {startMs, used, found}, or throws
  function align(markers, frames) {
    if (!markers.length) throw new Error('no elron1115 markers found (a clip needs about 25 s to be sure of one)');
    const ok = markers.filter(m => frames.some(f => f.us !== null && Math.abs(f.t_ms - m.tMs) <= 250 &&
      Math.abs(value(f.us) - m.v) <= 2));
    if (!ok.length) throw new Error('this audio does not match this tone file (wrong session, or the .srt was cut or cropped)');
    const starts = ok.map(m => m.tMs - m.pos * 1000).sort((a, b) => a - b);
    const startMs = starts[starts.length >> 1];
    if (starts.some(s => Math.abs(s - startMs) > 750))
      throw new Error('markers disagree: the audio looks spliced, had pieces removed, or changed speed');
    return { startMs, used: ok.length, found: markers.length };
  }

  async function load(file, progress) {
    const ctx = new OfflineAudioContext(1, 1, SR);        // decodeAudioData resamples to 16 kHz
    const buf = await ctx.decodeAudioData(await file.arrayBuffer());
    const x = buf.getChannelData(0).slice();
    for (let c = 1; c < buf.numberOfChannels; c++) buf.getChannelData(c).forEach((v, i) => { x[i] += v; });
    const peaks = new Float32Array(Math.ceil(x.length / 160));      // 100 per second
    x.forEach((v, i) => { const k = i / 160 | 0; if (Math.abs(v) > peaks[k]) peaks[k] = Math.abs(v); });
    return { markers: await find(x, progress), peaks, max: peaks.reduce((a, v) => Math.max(a, v), 1e-6) };
  }

  // chunks are uploaded to the Pi as they arrive; only unsent ones stay in memory
  async function record(base, warn) {
    if (!navigator.mediaDevices) throw new Error('the mic needs https or localhost (use the SSH tunnel)');
    const mic = await navigator.mediaDevices.getUserMedia({ audio:
      { echoCancellation: false, noiseSuppression: false, autoGainControl: false, channelCount: 1 } });
    const ctx = new AudioContext();
    await ctx.resume();
    const out = new MediaStreamAudioDestinationNode(ctx, { channelCount: 1 });
    ctx.createMediaStreamSource(mic).connect(out);
    const rec = new MediaRecorder(out.stream, { audioBitsPerSecond: 128000 }), queue = [];
    const id = new Date().toISOString().slice(0, 19).replace(/[-:]/g, '').replace('T', '-') +
      '-' + Math.random().toString(36).slice(2, 6);
    let name, offset = 0, sending = null, fatal = null;

    async function pump() {
      while (queue.length && !fatal) {
        try {
          const r = await fetch(`${base}/audio?name=${name}&offset=${offset}`,
            { method: 'POST', body: queue[0], signal: AbortSignal.timeout(15000) });
          if (r.status >= 400 && r.status < 500) fatal = new Error('the Pi refused the upload (' + r.status + ')');
          if (!r.ok) throw new Error('HTTP ' + r.status);
          offset += queue.shift().size;
        } catch (e) {
          warn(fatal ? fatal.message : 'upload stalled, retrying: keep this tab open');
          if (!fatal) await new Promise(ok => setTimeout(ok, 2000));
        }
      }
      sending = null;
    }
    rec.ondataavailable = e => {
      if (!e.data.size || fatal) return;
      if (!name) {
        const type = e.data.type || rec.mimeType;
        name = `elron1115_${id}.${/mp4/.test(type) ? 'm4a' : /ogg/.test(type) ? 'ogg' : 'webm'}`;
      }
      queue.push(e.data);
      if (!sending) sending = pump();
    };
    rec.start(1000);
    let next = 0;
    return {
      // call on every live reading while the tone is recording
      mark(tMs, g) {
        if (ctx.currentTime < next || g == null || tMs < 0) return;
        next = ctx.currentTime + EVERY_S;
        const data = marker(tMs, g), buf = ctx.createBuffer(1, data.length, SR);
        buf.copyToChannel(data, 0);
        const src = ctx.createBufferSource();
        src.buffer = buf; src.connect(out); src.start();
      },
      stop: () => new Promise(done => {
        rec.onstop = async () => {
          mic.getTracks().forEach(t => t.stop()); ctx.close();
          await sending;
          done({ name, error: fatal });
        };
        rec.stop();
      }),
    };
  }

  return { record, load, align, marker, find, LEN, SR };
})();
if (typeof module !== 'undefined') module.exports = ElronAudio;
