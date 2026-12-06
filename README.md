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

## Setup

Needs Python 3.13 (the voice model's libraries don't support 3.14 yet), Ollama, and an NVIDIA GPU
for the voice and the LLM. Without one, set `tts_device = "cpu"`, which is slower.

```powershell
py -3.13 -m venv .venv313
.\.venv313\Scripts\pip install torch --index-url https://download.pytorch.org/whl/cu128
$env:CMAKE_POLICY_VERSION_MINIMUM = "3.5"     # a dependency doesn't build with CMake 4 otherwise
.\.venv313\Scripts\pip install -r requirements.txt
.\.venv313\Scripts\python install.py              # add --game "D:\...\Portal 2" if it's elsewhere
ollama pull gemma4:e4b
```

The LLM is set in `config.toml`. The default is `gemma4:e4b` on Ollama. It was tested against
`qwen3.5:4b`, which ignored the scripted lines. Gemma replies in about 3 s on an RTX 4060 Ti.

| Where the model runs | `backend` | `base_url` | `model` |
|---|---|---|---|
| Ollama on this PC | `openai` | `http://localhost:11434/v1` | `gemma4:e4b` |
| llama.cpp server on another machine | `openai` | `http://<server-ip>:8080/v1` | anything, plus `api_key` if it has one |
| Any OpenAI-compatible cloud | `openai` | the provider's URL | its model, plus `api_key` |
| Claude | `anthropic` | (ignored) | `claude-opus-5-5` |

For Claude, sign in with `ant auth login`, or set `ANTHROPIC_API_KEY`, or put the key in `api_key`.

Also check `[voice]`: set `microphone` if your Windows default is a virtual device
(list them with `python companion.py --mics`).

## Play

1. Once: in Steam, right-click Portal 2 → Properties → Launch options:
   `-condebug -netconport 2121 -netconpassword <a word of your choice>`, and put the same word in
   `netcon_password` in `config.toml`. `-condebug` makes the game write the console log the companion
   reads. The other two let the companion draw the subtitles: one caption box with what GLaDOS
   really says, what you said, and the other characters. It turns the game's own captions off
   (`closecaption 0`) so nothing shows twice; type `closecaption 1` in the game console to get them back.
   With `debug = true` under `[subtitles]` her lines are marked `[AI]` (written by the model) and `[GAME]` (scripted).
   The password matters: the console port can be reached from your local network.
2. Start the companion: `.\.venv313\Scripts\python companion.py`
3. Start Portal 2 and play the campaign.
4. Hold **V** (configurable) to talk to GLaDOS, or type in the companion window.

Uninstall: `.\.venv313\Scripts\python install.py --uninstall`

## Limits

- Only lines played by GLaDOS's scene script are captured. That's every campaign line found
  so far, but a couple of maps also reference a GLaDOS scene directly, so a rare line may stay silent.
- When she adapts a line there's a delay of about 3 s for the LLM, plus the voice generation.
- The GLaDOS voice speaks English only.
- The game keeps running while you talk. Puzzles don't pause.
- Wheatley, the announcer and the cores keep their original voices.
- Single-player campaign only, not co-op.
