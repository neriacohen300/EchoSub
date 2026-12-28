// Saves the code and says at once whether EchoSub accepts it.
const input = document.querySelector("input"), status = document.querySelector("p");

function say(text, bad = false) {
  status.textContent = text;
  status.className = bad ? "bad" : "";
}

async function check() {
  const reply = await chrome.runtime.sendMessage({ check: true });
  if (reply?.paired) say("Connected to EchoSub.");
  else if (reply?.refused) say("EchoSub does not accept this code. Compare it with the one in EchoSub's window.", true);
  else say("Code saved. To check it, choose the YouTube mode in EchoSub and press Start, then save again.");
}

document.querySelector("form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const code = input.value.toUpperCase().replace(/[^A-Z0-9]/g, "");
  if (code.length !== 8) return say("The code has 8 letters and digits.", true);
  await chrome.storage.local.set({ code });
  check();
});

chrome.storage.local.get("code").then(({ code }) => {
  if (!code) return say("Choose the YouTube mode in EchoSub to see the code. You type it only once.");
  input.value = `${code.slice(0, 4)}-${code.slice(4)}`;
  check();
});
