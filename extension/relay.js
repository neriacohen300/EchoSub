// Keeps the sound of this page until EchoSub has it, so that EchoSub can be started in the middle of a video.
(() => {
  const PAGE = crypto.randomUUID();
  const KEEP = 60e6, KEEP_MIXED = 150e6, BATCH = 1e6; // bytes kept per page, the same if the picture is in them too, and sent at once
  let pieces = [], first = 0, kept = 0; // pieces[0] has the number `first`
  let state = null, sent = 0, busy = false, wait = 0;

  window.addEventListener("message", (e) => {
    const m = e.source === window && e.origin === location.origin && e.data?.echosub;
    if (!m) return;
    if (m.kind === "state") {
      const changed = !state || state.playing !== m.playing || state.rate !== m.rate || state.source !== m.source || Math.abs(m.time - state.time) > 1;
      state = m;
      if (changed) flush();
    } else if (m.kind === "audio") {
      pieces.push(m);
      kept += m.data.byteLength;
      while (kept > (/^video/i.test(m.mime) ? KEEP_MIXED : KEEP) && pieces.length > 1) { kept -= pieces.shift().data.byteLength; first++; }
    }
  });

  const hold = (on) => window.postMessage({ echosubHold: on }, location.origin); // to hook.js

  const text = (buffer) => {
    const bytes = new Uint8Array(buffer);
    let s = "";
    for (let i = 0; i < bytes.length; i += 32768) s += String.fromCharCode.apply(null, bytes.subarray(i, i + 32768));
    return btoa(s);
  };

  async function flush() {
    if (busy || !state) return;
    busy = true;
    let again = false; // the video waits for its first subtitles, so ask again soon
    try {
      const from = Math.max(sent, first), batch = [];
      for (let i = from - first, size = 0; i < pieces.length && size < BATCH; i++) {
        size += pieces[i].data.byteLength;
        batch.push({ ...pieces[i], data: text(pieces[i].data) });
      }
      const reply = await chrome.runtime.sendMessage({ page: PAGE, state, title: document.title, site: location.hostname, from, pieces: wait ? [] : batch });
      if (reply && Number.isInteger(reply.next)) { sent = reply.next; wait = 0; again = reply.hold === true; } // the number EchoSub wants next; 0 after it was started
      else wait = 4; // EchoSub is not running or does not accept the code: only ask again now and then
    } catch { wait = 40; } // the extension was reloaded; this page needs a reload too
    busy = false;
    hold(again);
    if (!wait && sent < first + pieces.length) setTimeout(flush, 0);
    else if (again) setTimeout(flush, 100);
  }
  setInterval(() => { if (wait > 1) wait--; else flush(); }, 250);
})();
