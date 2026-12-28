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

chrome.runtime.onMessage.addListener((message, _sender, reply) => {
  pass(message).then(reply, () => reply(null)); // null: EchoSub is not running in its YouTube mode, or did not answer
  return true; // the reply comes later
});
