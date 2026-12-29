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
