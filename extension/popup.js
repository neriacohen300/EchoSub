// Saves the code and says at once whether EchoSub accepts it.
// In the language of the browser. English is also here because a browser that has not reloaded the extension after an update knows no messages.
const ENGLISH = {
  label: "Code shown in EchoSub",
  save: "Save",
  connected: "Connected to EchoSub.",
  refused: "EchoSub does not accept this code. Compare it with the one in EchoSub's window.",
  saved: "Code saved. To check it, choose the YouTube mode in EchoSub and press Start, then save again.",
  length: "The code has 8 letters and digits.",
  first: "Choose the YouTube mode in EchoSub to see the code. You type it only once.",
  siteOff: "EchoSub does not work on this site yet.",
  siteOn: "EchoSub works on this site.",
  allow: "Use EchoSub here too",
  stop: "Stop using it here",
  siteNote: "The browser will ask you. The sound of videos on this site then goes to EchoSub on this PC, and nowhere else. Protected films and some players do not work.",
};
const text = (name) => chrome.i18n.getMessage(name) || ENGLISH[name];
const input = document.querySelector("input"), status = document.querySelector("p");
document.querySelector("label").textContent = text("label");
document.querySelector("button").textContent = text("save");
if (chrome.i18n.getMessage("label")) {
  document.documentElement.dir = chrome.i18n.getMessage("@@bidi_dir");
  document.documentElement.lang = chrome.i18n.getUILanguage();
}

function say(name, bad = false) {
  status.textContent = text(name);
  status.className = bad ? "bad" : "";
}

async function check() {
  const reply = await chrome.runtime.sendMessage({ check: true });
  if (reply?.paired) say("connected");
  else if (reply?.refused) say("refused", true);
  else say("saved");
}

document.querySelector("form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const code = input.value.toUpperCase().replace(/[^A-Z0-9]/g, "");
  if (code.length !== 8) return say("length", true);
  await chrome.storage.local.set({ code });
  check();
});

chrome.storage.local.get("code").then(({ code }) => {
  if (!code) return say("first");
  input.value = `${code.slice(0, 4)}-${code.slice(4)}`;
  check();
});

// The site of the tab in front. Players often sit in a frame of another site, so those that are large are asked for too.
const LARGE = 200 * 150;
async function site() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!/^https?:/.test(tab?.url ?? "")) return; // the browser's own pages
  const { hostname, origin } = new URL(tab.url);
  if (hostname === "www.youtube.com" || hostname === "youtube.com") return;
  const frames = await chrome.scripting.executeScript({
    target: { tabId: tab.id },
    func: (least) => [...document.querySelectorAll("iframe")].filter((f) => f.clientWidth * f.clientHeight >= least).map((f) => f.src),
    args: [LARGE],
  }).then(([{ result }]) => result, () => []);
  // Without the port, which such patterns do not know
  const patterns = [...new Set([origin, ...frames].filter((u) => /^https?:/.test(u)).map((u) => new URL(u)).map((u) => `${u.protocol}//${u.hostname}/*`))]
    .filter((p) => p !== "https://www.youtube.com/*");
  const part = document.querySelector("section"), button = part.querySelector("button");
  const on = await chrome.permissions.contains({ origins: patterns });
  part.querySelector("b").textContent = hostname;
  part.querySelector("span").textContent = text(on ? "siteOn" : "siteOff");
  part.querySelector("small").textContent = on ? "" : text("siteNote");
  button.textContent = text(on ? "stop" : "allow");
  button.className = on ? "off" : "";
  button.addEventListener("click", () => {
    chrome.storage.session.set({ reload: tab.id });
    const change = on ? chrome.permissions.remove({ origins: patterns }) : chrome.permissions.request({ origins: patterns });
    change.then(() => window.close(), () => {});
  });
  part.hidden = false;
}
site();
