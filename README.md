# Aperture Unscripted: talk back to GLaDOS

A Portal 2 mod that mutes GLaDOS's voice and has a companion app speak her lines instead,
in a GLaDOS voice model. Hold a key to answer her. She reacts, and her next scripted lines
change to fit what you said, but the story stays canon. She only knows the story up to
the chapter you're in.

## How it works

- **In the game:** `install.py` puts a modified `glados.nut` in `Portal 2/portal2_dlc3/`.
  It's Valve's own script plus a small hook (`game/portallm_hook.nut`), packed as `pak01_dir.vpk`.
  It also copies `portal2_dlc2`'s sound index there; without it, every sound in the game fails to load.
  Scenes still play as normal, so doors, elevators and map events keep their timing. Only the GLaDOS
  voice mixer is set to 0, and each line is printed to the game console (`portal2/console.log`).
- **Companion (`companion.py`):** reads that log and looks up each line in the game's own subtitles.
  - GLaDOS's lines are always said word for word. Right after you speak, the LLM sees her next
    line as a "[GAME]" cue together with your conversation and adds a short lead-in that answers you,
    so the line fits what you said (`adapt_beats` sets for how many lines). Otherwise she says it instantly.
  - Lines that fire while she's still talking are merged, so none get cut off.
  - Her scripted lines are voiced ahead of time in the background, whenever she isn't talking
    (the current map first), and kept in `models/voice_cache/`, so they play the moment the game
    triggers them. The first full run takes a few minutes; after that it's instant.
  - Wheatley's lines are added as context she hears.
  - Push-to-talk is transcribed with Whisper, with "GLaDOS" as a hotword, so "GLaDOS" isn't heard as "glitters".
  - Speech uses the [GLaDOS TTS](https://huggingface.co/WarriorMama777/GLaDOS_TTS) model
    (Style-Bert-VITS2, NeutralStyle), downloaded on first start.

No Valve files are changed or shipped. The installer builds the hooked script from your own
copy of the game.

## What you need

- Windows with an **NVIDIA graphics card** (it runs the voice and the AI). Without one it still works, just slower: see "Something wrong?" below.
- **Portal 2** from Steam.
- A **microphone**.
- Several GB of free disk space for the AI and voice models, and an internet connection for the first start.

## Install (once)

Do these steps in order. You only do this once.

1. **Install Python 3.13.** Go to [python.org/downloads](https://www.python.org/downloads/windows/), download the
   newest "Python 3.13" "Windows installer (64-bit)", run it and click **Install Now**.
   (Version 3.14 doesn't work yet; it has to be 3.13.)
2. **Install Ollama** (it runs the AI that writes GLaDOS's replies): download it from
   [ollama.com/download](https://ollama.com/download) and run the installer.
3. **Download this mod:** on the GitHub page, click the green **Code** button → **Download ZIP**.
   Right-click the downloaded file → **Extract All**, and put the folder somewhere easy, like your Documents.
4. **Close Portal 2** if it's running.
5. **Open PowerShell in the mod folder:** open the extracted folder in File Explorer (the one with
   `companion.py` in it), click the address bar at the top, type `powershell` and press Enter.
   A blue or black window opens.
6. **Copy these lines into that window**, one at a time, and press Enter after each.
   Wait until each one is done (you see the blinking cursor again) before the next. Some take several minutes.

   ```powershell
   py -3.13 -m venv .venv313
   .\.venv313\Scripts\pip install torch --index-url https://download.pytorch.org/whl/cu128
   $env:CMAKE_POLICY_VERSION_MINIMUM = "3.5"
   .\.venv313\Scripts\pip install -r requirements.txt
   .\.venv313\Scripts\python install.py
   ollama pull gemma4:e4b
   ```

   If `install.py` says "Portal 2 not found", your game is on another drive. In Steam, right-click
   Portal 2 → **Manage** → **Browse local files**, copy that folder's path from the address bar, and run
   `.\.venv313\Scripts\python install.py --game "PASTE THE PATH HERE"`.
7. **Pick a password** for the subtitles (any word, for example `cake42`). It keeps other devices on your
   network out of your game's console.
   - Open `config.toml` in the mod folder with Notepad (right-click → **Open with** → **Notepad**),
     find the line `netcon_password = ""`, put your word between the quotes (`netcon_password = "cake42"`) and save.
   - In Steam, right-click Portal 2 → **Properties** → **General**. In **Launch Options**, type
     `-condebug -netconport 2121 -netconpassword cake42` (with your word at the end) and close the window.

## Play

1. Open PowerShell in the mod folder (step 5 above) and run:

   ```powershell
   .\.venv313\Scripts\python companion.py
   ```

   Leave this window open while you play. The first time, it downloads the GLaDOS voice and prepares
   her lines, which takes a few minutes.
2. Start Portal 2 and play the campaign (New Game or a saved game).
3. **Hold V** and speak to answer GLaDOS; let go when you're done. You can also type in the PowerShell window.
4. When you're finished, close the game and the PowerShell window.

Captions: the mod shows its own caption box (what GLaDOS says, what you said, and the other characters)
and turns the game's own captions off so nothing shows twice. To get the game's captions back, open the
game console and type `closecaption 1`.

## Something wrong?

- **GLaDOS doesn't hear you:** your microphone may not be the Windows default. Run
  `.\.venv313\Scripts\python companion.py --mics`, find yours in the list, and put its name after
  `microphone =` in `config.toml`.
- **No captions in the game:** check that the word in Steam's launch options and in `config.toml` is the same.
- **No NVIDIA card, or the voice crashes:** in `config.toml`, set `tts_device = "cpu"`.
- **Uninstall:** run `.\.venv313\Scripts\python install.py --uninstall`, remove the launch options in
  Steam, and delete the mod folder.

## For advanced users

**Another AI model.** The AI is set in `config.toml`. The default is `gemma4:e4b` on Ollama, which replies
in about 3 s on an RTX 4060 Ti. `qwen3.5:4b` was also tested and ignored the scripted lines.

| Where the model runs | `backend` | `base_url` | `model` |
|---|---|---|---|
| Ollama on this PC | `openai` | `http://localhost:11434/v1` | `gemma4:e4b` |
| llama.cpp server on another machine | `openai` | `http://<server-ip>:8080/v1` | anything, plus `api_key` if it has one |
| Any OpenAI-compatible cloud | `openai` | the provider's URL | its model, plus `api_key` |
| Claude | `anthropic` | (ignored) | `claude-opus-5-5` |

For Claude, sign in with `ant auth login`, or set `ANTHROPIC_API_KEY`, or put the key in `api_key`.

**Launch options, explained.** `-condebug` makes the game write the console log the companion reads.
`-netconport` and `-netconpassword` let the companion draw the captions. With `debug = true` under
`[subtitles]`, her lines are marked `[AI]` (written by the model) and `[GAME]` (scripted).

## Limits

- Only lines played by GLaDOS's scene script are captured. That's every campaign line found
  so far, but a couple of maps also reference a GLaDOS scene directly, so a rare line may stay silent.
- When she adapts a line there's a delay of about 3 s for the LLM, plus the voice generation.
- The GLaDOS voice speaks English only.
- The game keeps running while you talk. Puzzles don't pause.
- Wheatley, the announcer and the cores keep their original voices.
- Single-player campaign only, not co-op.
