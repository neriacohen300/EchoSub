// Runs inside the page. Copies the sound the player hands to the browser and reports where playback is.
// Must not disturb the player: every addition is wrapped, and the original function always runs. The one thing it does to the video is to
// let it wait for its first subtitles, if EchoSub asks for that.
(() => {
  const PIECE = 2e6; // bytes sent to EchoSub at once; players that mix picture and sound hand over more
  const sources = new WeakMap(); // MediaSource -> number
  const byUrl = new Map(); // blob URL -> number of its MediaSource
  const tracks = new WeakMap(); // audio SourceBuffer -> { source, buffer, part, mime, offset, fresh }
  const heard = new Set(); // numbers of the sources that have sound
  const players = new Set(); // WeakRefs of videos that played; some sites hide theirs where a search does not find them
  let sourceNo = 0, bufferNo = 0;

  const quietly = (f) => { try { return f(); } catch { return undefined; } };
  const send = (message, give) => window.postMessage({ echosub: message }, location.origin, give);
  const numberOf = (ms) => { if (!sources.has(ms)) sources.set(ms, ++sourceNo); return sources.get(ms); };
  const hasSound = (mime) => /^audio\/|mp4a|opus|vorbis|[ae]c-3|flac/i.test(mime); // also in a stream together with the picture
  const isInit = (b) => (b[0] === 0x1a && b[1] === 0x45 && b[2] === 0xdf && b[3] === 0xa3) || // WebM
    (b[4] === 0x66 && b[5] === 0x74 && b[6] === 0x79 && b[7] === 0x70); // MP4 "ftyp"

  const wrap = (owner, name, before) => {
    const original = owner[name];
    owner[name] = function (...args) {
      const after = quietly(() => before.call(this, ...args));
      const result = original.apply(this, args);
      if (after) quietly(() => after(result));
      return result;
    };
  };

  wrap(MediaSource.prototype, "addSourceBuffer", function (mime) {
    return (buffer) => {
      if (hasSound(mime))
        tracks.set(buffer, { source: numberOf(this), buffer: ++bufferNo, part: 0, mime: String(mime), offset: 0, fresh: true });
    };
  });
  wrap(URL, "createObjectURL", function (object) {
    return (url) => { if (object instanceof MediaSource) byUrl.set(url, numberOf(object)); };
  });
  wrap(SourceBuffer.prototype, "abort", function () {
    const t = tracks.get(this);
    if (t) t.fresh = true;
  });
  wrap(SourceBuffer.prototype, "changeType", function (mime) {
    const t = tracks.get(this);
    if (t) { t.mime = String(mime); t.fresh = true; }
  });
  wrap(SourceBuffer.prototype, "appendBuffer", function (data) {
    const t = tracks.get(this);
    if (!t) return;
    const view = ArrayBuffer.isView(data) ? new Uint8Array(data.buffer, data.byteOffset, data.byteLength) : new Uint8Array(data);
    const init = isInit(view);
    if (init || t.fresh || this.timestampOffset !== t.offset) t.part++; // the bytes do not continue the ones before
    t.fresh = false;
    t.offset = this.timestampOffset;
    heard.add(t.source);
    for (let at = 0; at < view.length; at += PIECE) {
      const { buffer } = view.slice(at, at + PIECE);
      send({ kind: "audio", source: t.source, buffer: t.buffer, part: t.part, init: init && !at, mime: t.mime, offset: t.offset, data: buffer }, [buffer]);
    }
  });
  wrap(HTMLMediaElement.prototype, "play", function () {
    for (const p of players) if (p.deref() === this) return; else if (!p.deref()) players.delete(p);
    players.add(new WeakRef(this));
  });

  const EXEMPT = ".ad-showing, ytd-video-preview"; // YouTube's marks for an advertisement and a preview in a list
  const UNSURE = 2000, LONGEST = 15000, ECHO = 300, FREE = 1000;
  // ms: without word from EchoSub, altogether, in which the player itself may press play, and in which an older answer is ignored after that
  let current = null, held = null, free = 0; // the video last reported; { video, since, news } while it waits; no waiting before `free`

  function goOn() {
    const { video } = held;
    held = null; // first, so that this play is not taken for the user's
    if (video.paused && !video.ended) video.play()?.catch(() => {});
  }
  function hold(on) {
    const now = performance.now();
    if (held) on ? (held.news = now) : goOn();
    else if (on && now > free && current && !current.paused && !current.ended) {
      held = { video: current, since: now, news: now };
      current.pause();
    }
  }
  function played(video) {
    if (held?.video !== video) return;
    if (performance.now() - held.since < ECHO) video.pause();
    else { held = null; free = performance.now() + FREE; } // the user does not want to wait
  }
  window.addEventListener("message", (e) => {
    if (e.source === window && e.origin === location.origin && typeof e.data?.echosubHold === "boolean") quietly(() => hold(e.data.echosubHold));
  });

  const sourceOf = (video) => byUrl.get(video.src) ?? byUrl.get(video.currentSrc);
  function report() {
    const now = performance.now();
    if (held && (now - held.news > UNSURE || now - held.since > LONGEST)) { free = now + FREE; goOn(); }
    let best = null, score = -1;
    const videos = new Set(document.querySelectorAll("video, audio"));
    for (const p of players) if (p.deref()) videos.add(p.deref());
    for (const v of videos) {
      if (!heard.has(sourceOf(v))) continue;
      const s = (v.paused ? 0 : 1e9) + v.clientWidth * v.clientHeight;
      if (s > score) { best = v; score = s; }
    }
    if (!best) return;
    current = best;
    watch(best);
    send({
      kind: "state", source: sourceOf(best), time: best.currentTime, rate: best.playbackRate, at: Date.now() / 1000,
      playing: !best.paused && !best.seeking && !best.ended && best.readyState >= 3,
      duration: Number.isFinite(best.duration) ? best.duration : null,
      held: held?.video === best, exempt: !!best.closest(EXEMPT),
    });
  }
  const watched = new WeakSet();
  function watch(video) {
    if (watched.has(video)) return;
    watched.add(video);
    video.addEventListener("play", () => quietly(() => played(video)));
    for (const event of ["play", "playing", "pause", "waiting", "seeking", "seeked", "ratechange", "ended"])
      video.addEventListener(event, () => quietly(report));
  }
  setInterval(() => quietly(report), 250);
})();
