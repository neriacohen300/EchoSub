// Passes messages to EchoSub on this PC, with the code the user typed into popup.html. Nothing else is contacted.
async function pass(message) {
  const { code = "" } = await chrome.storage.local.get("code");
  const r = await fetch(`http://127.0.0.1:47823/${message.check ? "pair" : "media"}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-EchoSub-Code": code },
    body: JSON.stringify(message),
    signal: AbortSignal.timeout(5000), // an answer can get lost on the way (seen with an antivirus program); then the same is sent again
  });
  return r.ok ? r.json() : { refused: r.status === 401 };
}

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (sender.frameId && sender.tab?.title) message.title = sender.tab.title; // a player in a frame: the page around it has the better title
  pass(message).then(reply, () => reply(null)); // null: EchoSub is not running in its YouTube mode, or did not answer
  return true; // the reply comes later
});

// Sites other than YouTube, each one only after the user allowed it in popup.html and in the browser's own question.
const BUILT_IN = /^https:\/\/www\.youtube\.com\/|^http:\/\/127\.0\.0\.1:47823\//;

async function followPermissions() {
  const { origins = [] } = await chrome.permissions.getAll();
  const matches = origins.filter((o) => !BUILT_IN.test(o));
  const there = await chrome.scripting.getRegisteredContentScripts();
  if (String([...(there[0]?.matches ?? [])].sort()) === String([...matches].sort())) return; // the browser keeps them; a page that opens now must not miss them
  if (there.length) await chrome.scripting.unregisterContentScripts();
  if (!matches.length) return;
  const common = { matches, runAt: "document_start", allFrames: true };
  await chrome.scripting.registerContentScripts([{ id: "hook", js: ["hook.js"], world: "MAIN", ...common }, { id: "relay", js: ["relay.js"], ...common }]);
}
let following = Promise.resolve(); // one after the other
const follow = () => (following = following.then(followPermissions).catch(() => {}));

async function changed() {
  await follow();
  // The popup is closed by the browser's question, so what comes after the answer has to happen here.
  const { reload } = await chrome.storage.session.get("reload");
  await chrome.storage.session.remove("reload");
  if (reload !== undefined) chrome.tabs.reload(reload).catch(() => {});
}
chrome.permissions.onAdded.addListener(changed);
chrome.permissions.onRemoved.addListener(changed);
chrome.runtime.onInstalled.addListener(follow);
chrome.runtime.onStartup.addListener(follow);
