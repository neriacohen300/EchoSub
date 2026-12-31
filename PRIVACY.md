# Privacy

This covers the EchoSub program for Windows and Linux and the EchoSub extension for Chrome and Brave. Last changed: 2026-12-31.

**EchoSub has no server, no account, no advertising and no usage statistics. What you listen to is turned into text on your own PC and is not sent anywhere,
unless you yourself let another of your computers do that work.**

## The browser extension

It works on youtube.com and on the sites you allow yourself, one by one, and does one thing: it gives the EchoSub program on the same PC what it needs to show subtitles on time.

- **What it reads:** on those pages, the sound the page has loaded, the playback position, whether the video is playing, its length, the title of the page and the name of the site.
- **Where that goes:** only to the EchoSub program on the same PC, at the address 127.0.0.1, which never leaves the computer. If EchoSub is not running in its YouTube
  mode, the sound of the page stays in the page's memory (at most 60 MB) and is gone when you close it.
- **What it stores:** only the pairing code you type, in the browser on that PC.
- **What it changes:** it can pause a video for some seconds until its first subtitles are ready. You can turn that off in EchoSub.
- **Other sites:** none is allowed at first. When you click the extension's icon, it looks at the address of that page and of the players in it, to offer that site. Only if you press **Use EchoSub here too**
  and agree to the browser's question does it work there, until you press **Stop using it here**.
- It does not read any other website, your YouTube account, your history or your cookies. Nothing is sold or given to anyone, used for advertising or credit decisions, or read by a
  person.

## The program

- **Sound and transcripts** are kept in memory. A transcript is written to a file only if you save it, or turn on **Save every transcript**, which is off at first.
- **Settings, logs and models** are in `%APPDATA%\EchoSub` and `%LOCALAPPDATA%\EchoSub`, on Linux in `~/.config/EchoSub` and `~/.local/share/EchoSub`. Logs contain no text of what was said.
- **Subtitles from a file** are read on your PC. The button **Search OpenSubtitles** only opens opensubtitles.com in your browser; EchoSub sends nothing there.
- **Two computers** (off at first): if you choose **Another computer** under **Run on**, the sound that EchoSub hears goes to that computer, and the words come back; to be translated, text goes there too.
  You connect the two with a code. The connection is encrypted and is only accepted within your own network. The other computer keeps neither sound nor text. A computer that works for others answers
  every EchoSub in its network that asks who does, with its name.
- **The internet** is used only when you ask for it: to download models (huggingface.co) and NVIDIA's library (files.pythonhosted.org), and to look for updates (github.com).
  Those sites see your IP address, as with any download, and have their own privacy rules.
- **Report a problem** sends nothing by itself. You see the whole text, can change it, and decide whether to post it on GitHub, where everyone can read it.

## Questions

Ask at https://github.com/neriacohen300/EchoSub/issues. Everyone can read what is written there.
