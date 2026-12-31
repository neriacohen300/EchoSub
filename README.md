# EchoSub

Subtitles and translation for whatever plays on your PC, with Windows or Linux. Everything runs on your own computer: no account, no cloud, no cost.

- **About 100 spoken languages**, found automatically or chosen. Hebrew uses the dedicated model of [ivrit.ai](https://www.ivrit.ai/).
- **Real-time translation** into about 85 languages, with or without the original text.
- **Subtitles on time**, not trailing behind, for YouTube, podcasts and most other windows (see the modes below).
- **Your design:** font, size, colors, outline or shadow, box, opacity, position. Hebrew, Arabic and other right-to-left text is shown correctly.

> **Status: alpha.** It works on the PC it was developed on (Windows 11, i5-14400F, RTX 5060). Other PCs have not been tried yet, so please report
> what happens on yours. **The Linux version is new and was only tried in a virtual machine** (Ubuntu 26.04, GNOME on Wayland).

## Install on Windows

You need Windows 11 and about 3 to 12 GB of free space, depending on the models you choose. Windows 10 may work but was never tried. macOS is not supported.

1. Download `EchoSub-…-setup.exe` from [Releases](https://github.com/neriacohen300/EchoSub/releases) and open it. Windows may warn, because the program is not
   signed: choose **More info**, then **Run anyway**. It installs for your account only and needs no administrator rights.
2. Open EchoSub from the Start menu. A short guide asks what you listen to and what for, and helps you add the browser extension for YouTube. **Setup guide**
   opens it again. Then press **Start**. EchoSub asks before it downloads a speech or translation model, and only gets those your settings
   need. With an NVIDIA card it also asks for NVIDIA's cuBLAS library (0.6 GB, under NVIDIA's own licence).

To update, press **Check for updates** in EchoSub. It asks github.com only then, never by itself.

Models, settings and logs are in `%LOCALAPPDATA%\EchoSub` and `%APPDATA%\EchoSub`. To remove EchoSub, use **Installed apps** in the Windows settings; it asks
whether to delete those too. If you used the ZIP of version 0.1.0, you can move its `models` folder to `%LOCALAPPDATA%\EchoSub`, so nothing is downloaded again.

## Install on Linux

You need a 64-bit desktop PC (x86-64) with a system from 2022 or newer (glibc 2.34: Ubuntu 22.04, Debian 12, Fedora 35 and later), and PulseAudio or PipeWire, which every usual desktop has.

1. Download `EchoSub-…-x86_64.AppImage` from [Releases](https://github.com/neriacohen300/EchoSub/releases) into a folder where it can stay, such as `~/Apps`.
2. Allow it to run: right-click it, **Properties**, **Executable as Program** (or `chmod +x`). Then double-click it. If nothing happens, your system may lack FUSE; start it in a
   terminal with `--appimage-extract-and-run`.
3. In **Settings**, turn on **Show EchoSub in the menu of programs**.

**Check for updates** replaces that file. Models and logs are in `~/.local/share/EchoSub`, settings in `~/.config/EchoSub`; to remove EchoSub, turn the menu entry off and delete these
and the file. The browser extension is in `~/EchoSub/extension`.

What differs from Windows:
- **Wayland** (the normal case on new systems) lets no program see the windows of others. **Delay a window** works there for programs that run through X11 only, for instance a browser that
  was closed and then started with `--ozone-platform=x11`. The other modes work with everything.
- **Shortcut keys** work on X11. Under Wayland, add a shortcut in the keyboard settings of your desktop that calls EchoSub with `--press start` (or `hide`, `smaller`, `larger`). **Settings**
  shows the full commands.
- **NVIDIA cards** should work, but this was not tried. Without one, the processor makes the subtitles.

## From source

**On Windows,** double-click `EchoSub.cmd`. It sets up Python and the libraries in this folder with [uv](https://docs.astral.sh/uv/), and asks first if uv is
missing. The delayed window also needs `cargo build --release` in `mirror`. `python installer/build.py` makes the installer.

**On Linux:** `uv sync --python 3.11`, then `.venv/bin/python EchoSub.pyw`. `python installer/build_linux.py` makes the AppImage.

### Which PC

| PC | What EchoSub uses | Live subtitles trail by |
|---|---|---|
| NVIDIA card with 4 GB or more | Large models on the card | about 2 seconds |
| Any other, also with AMD or Intel graphics | Medium models on the processor | about 5 to 8 seconds on an i5-14400F |
| Slow processor | Choose **Whisper base** under **Settings**, **Model for other languages** | not measured |

Hebrew speech always uses a large ivrit.ai model, so on a processor it trails by 10 to 20 seconds. With **delayed sound** and 20 seconds of delay nearly all of them are on time (i5-14400F).

### Which speech model

**Automatic** suits most PCs. You can also choose, with one list for Hebrew and one for all other languages:

| Model | Download | Words wrong in our test |
|---|---|---|
| ivrit.ai large-v3 turbo (Hebrew) | 1.6 GB | 13.2% |
| ivrit.ai large-v3, full size (Hebrew) | 3.1 GB | 13.0% |
| Whisper large-v3 turbo | 1.6 GB | 2.7% (English) |
| Whisper large-v3, full size | 3.1 GB | 2.2% (English) |
| Whisper small / base | 0.5 / 0.15 GB | not compared; more mistakes |

The test was 15 minutes per language of read-aloud books, a third of it over music, on an RTX 5060. The Hebrew books are about a century old, and at least a third of the
Hebrew "mistakes" are only another spelling of the same word. The full-size models take about three times as long per pass, and need an NVIDIA card.

### Names and special terms

Names are what goes wrong most often. Write the ones you expect under **Settings**, **Names**, with commas between them, spelled as they should appear: `Dana Levi, Haifa`.
There is room for 150 letters. In two recorded company calls (4 minutes each) with the right names given, wrong words fell from 5.9% to 4.3% and from 11.2% to 9.1%.
Remove names that no longer fit; in two tests with names nobody said, none of them showed up in the subtitles.

## Modes

| Mode | For | Subtitles |
|---|---|---|
| **Live** | Everything, also games and calls | Trail the speech |
| **YouTube** | YouTube, and other sites you allow, in Brave or Chrome | On time, nothing is delayed |
| **Delay an app's sound** | Podcasts, radio | On time; you hear the app some seconds late |
| **Delay a window** | Other video | On time; you see and hear the window some seconds late |

Windows cannot delay another program's video, so EchoSub says plainly when subtitles are not synchronized.

### YouTube with subtitles on time

**Setup guide**, under **Settings**, leads you through these steps and shows when the extension is connected.

1. In Brave or Chrome, open `brave://extensions` or `chrome://extensions` and turn on **Developer mode**.
2. Choose **Load unpacked** and pick the `extension` folder of EchoSub: `%LOCALAPPDATA%\Programs\EchoSub\extension`, or the one in the source.
3. In EchoSub, choose **YouTube** and press **Start**.
4. Click the EchoSub icon in the browser (it may be behind the puzzle-piece button), type the code that EchoSub shows under **Settings** and press **Save**.
   This is needed only once.
5. Reload YouTube pages that were already open.

After updating EchoSub, reload the extension once: on the extensions page, press the round arrow on EchoSub's card, then reload the page with the video.

A video waits a moment at its start, or after you skip far, until its first subtitles are ready: under a second with an NVIDIA card in most of our tests, 5 to 10
seconds without one, never more than about 12. Press play to go on at once, or turn off **Wait for the first subtitles**. Advertisements do not wait.

**Live streams** wait once, for up to 12 seconds, to get enough sound for subtitles on time. You are that much further behind the live moment. (New, and not yet tried with a real live stream.)

**Other sites:** open the video, click the EchoSub icon in the browser and choose **Use EchoSub here too**. The browser asks as well; then the page loads again. TED, sites with the hls.js or
dash.js player, and many news sites hand over their sound like YouTube. Protected films (EchoSub says so) and some players, such as Twitch, do not work; use **Live** or **Delay a window** for them.

The extension works on youtube.com and on the sites you allowed, and nowhere else. It copies the sound the page has loaded to EchoSub on this PC, and to nowhere else. The only thing it does to a video is
to let it wait as described above.

### Delay a window

Choose the mode, pick the window and press **Start**. What you click shows after the delay. Protected video, such as Netflix, stays black.
This mode needs a small helper program. It is included in the folders under **Releases**; otherwise build it once with
[Rust](https://rustup.rs/): in the `mirror` folder, run `cargo build --release`.

### Shortcut keys

They also work while another program is in front, such as a full-screen video. Change them under **Settings**.

| Keys | What they do |
|---|---|
| Ctrl+Shift+F9 | Start or stop |
| Ctrl+Shift+F10 | Hide or show the subtitles |
| Ctrl+Shift+F11, Ctrl+Shift+F12 | Smaller or larger letters |

If another program already has one of them, EchoSub marks it there.

## Translation

Choose a language under **Translate to**. Hebrew to English and English to Hebrew have models of their own and are clearly better than the rest,
which one general model does. Translations are made sentence by sentence, can be wrong, and are not suited to anything important.

## TV captions

Turn on **TV captions** for captions as on television: at most two short lines, and a dash where another person starts to speak.

```
Are you coming with us?
- Yes, in a minute.
```

EchoSub hears that the speaker changes, not who it is. In a recorded meeting of four people who often interrupt each other, it marked about two of three changes, and
eight to nine of ten dashes were right. Quick words such as "okay" are missed most. A calm conversation of two works better. It needs a small model (6 MB), which
runs on the processor.

## Subtitles from a file

If you have subtitles for a film, EchoSub can show those instead of its own. On **Home**, press **Choose…** beside **Subtitles from a file**, or drop the file on the window (SRT, WebVTT, ASS, SSA or MicroDVD).

- **EchoSub finds the right place by listening.** It compares what is said with the file, usually for 5 to 30 seconds. Until then, and in videos the file does not belong to, you see EchoSub's own subtitles. After a
  skip in **Live** it needs about 5 to 10 seconds to find the new place. In an advertisement, it goes back to its own subtitles after a few seconds.
- **The file may be in another language**, for example Hebrew subtitles for an English film. EchoSub then needs a translator to compare them, and offers the download.
- **By hand:** choose the line you hear and press **I hear this line now**, or set how much later the subtitles should come.
- **Fit to a video file…** listens to six short places of a video on your PC and saves the subtitles beside it with the right times, for any player. If a film was cut differently, lines near the cut can be wrong.
- **Search OpenSubtitles…** opens their website. Subtitles there are made by other people, who may have rights to them.

## Two computers

A PC with a good graphics card can do the work for a weak laptop, on Windows or Linux:

1. On the strong PC, turn on **Settings > Let other computers use this one**. It shows a code. If a firewall asks, allow EchoSub in private networks (port 47820).
2. On the weak one, choose **Settings > Run on > Another computer**, type the code and press **Try**. Usually it finds the other one by itself; if not, type its address.

The sound plays on the weak computer, and its subtitles appear there, in all modes. Only the models work elsewhere. The connection is encrypted and stays in your network. **New code** shuts out
everybody who knows the old one. EchoSub has to be open on both; **Settings > Start EchoSub with the computer** helps on the strong one. The strong PC does not fall asleep while it works, but it cannot be woken up from the other one.

**The other way round:** a second computer can show the subtitles of the first, for example a laptop in front of somebody who does not hear well, while the film plays on the big PC.

1. On the PC that plays and makes the subtitles, turn on **Settings > Let other computers use this one** and **Show them the subtitles of this one**. The second is off until you turn it on.
2. On the other one, choose **Another computer** on the **Home** page, press **Enter code**, type the code, go back to **Home** and press **Start**.

The same subtitles then appear on both at the same moment, with the design chosen on each. The second computer needs no model and no graphics card. It keeps trying when the first is switched off, and its screen stays on.

## EchoSub in Hebrew

EchoSub's windows follow the language of Windows: Hebrew, from right to left, or English. To choose yourself, use **Settings**, **Language of this window**, then close EchoSub and
open it again. The languages of the subtitles do not depend on this.

## Transcript

Open **Transcript** to see everything that was said, with times. **Save as…** writes SRT or VTT subtitles, plain text with times, or a text for reading in paragraphs. For YouTube the times are those of
the video, so the file fits it. Each press of **Start** begins a new recording.

**Correcting:** double-click a subtitle to change its text, or empty it to remove it. For a name that was misheard throughout, search for it (Ctrl+F) and choose **Replace all…**. Ctrl+Z takes
corrections back. They change what you copy and save, not what is on the screen. **Replace all…** can also add a name to **Names** (under **Settings**), so that it is heard right next time.

**Search** finds words in it (Ctrl+F). **Subtitles for files…** makes subtitles for video or sound files without playing them; **Save beside files** puts them in the folder of each file, where most players find them.
You can also drop the files on the window. **Save every transcript**, under
**Settings**, writes each one to the folder `EchoSub` in your documents.

## Privacy

Sound is kept in memory only and never leaves your PC, unless you let another of your own computers do the work (see **Two computers**). What was said is written to a file only if you save the transcript or turn on **Save every transcript**, and never to a log. The internet is used only for the downloads you
agree to, and to ask github.com for a new version when you press **Check for updates**. OpenSubtitles.com is opened in your browser only when you press its button.

**Report a problem** shows technical details: your hardware, changed settings and the latest messages of the log. It leaves out what was said, the names you typed, your code
and your user name. You can change the text before you copy or save it. EchoSub sends nothing by itself.

## Credits

The models are not part of this project; EchoSub downloads them from their makers.

| Model | Used for | Licence |
|---|---|---|
| [ivrit-ai/whisper-large-v3-turbo-ct2](https://huggingface.co/ivrit-ai/whisper-large-v3-turbo-ct2) | Hebrew speech | Apache 2.0 |
| [ivrit-ai/whisper-large-v3-ct2](https://huggingface.co/ivrit-ai/whisper-large-v3-ct2) | Hebrew speech, full size | Apache 2.0 |
| OpenAI Whisper: [large-v3](https://huggingface.co/Systran/faster-whisper-large-v3), [large-v3-turbo](https://huggingface.co/mobiuslabsgmbh/faster-whisper-large-v3-turbo), [small](https://huggingface.co/Systran/faster-whisper-small), [base](https://huggingface.co/Systran/faster-whisper-base) | Speech in other languages | MIT |
| [quickmt-he-en](https://huggingface.co/quickmt/quickmt-he-en), [quickmt-en-he](https://huggingface.co/quickmt/quickmt-en-he) | Hebrew-English translation | CC BY 4.0 |
| Meta M2M-100, converted: [1.2B](https://huggingface.co/jncraton/m2m100_1.2B-ct2-int8), [418M](https://huggingface.co/jncraton/m2m100_418M-ct2-int8) | Other translation | MIT |
| [pyannote segmentation 3.0](https://huggingface.co/onnx-community/pyannote-segmentation-3.0), converted | Changes of speaker, for TV captions | MIT |

Built with [faster-whisper](https://github.com/SYSTRAN/faster-whisper), [CTranslate2](https://github.com/OpenNMT/CTranslate2) and
[Qt for Python](https://doc.qt.io/qtforpython/).

## Licence

Copyright (C) 2026 neriacohen300

EchoSub is free software under the [GNU General Public License, version 3](LICENSE). You may use, change and share it. If you distribute it or a changed
version, you must pass on the source code under the same licence. There is no warranty.

Additional permission under section 7 of that licence: you may combine EchoSub with NVIDIA's CUDA libraries (such as cuBLAS) and distribute the
result, although those libraries are not free software. They are not part of this project; EchoSub downloads cuBLAS
only on PCs with an NVIDIA card. The installer contains cuDNN, as part of CTranslate2, and other programs listed in `THIRD-PARTY.txt`.
