"""Portallm companion: talk back to GLaDOS while you play Portal 2.

Watches the log written by the in-game hook. When GLaDOS starts a line, it speaks
the original canon text. Hold the push-to-talk key (or type here) to answer her.
An LLM replies in character with the story up to where you are now.

    python companion.py            run (reads config.toml)
    python companion.py --mics     list microphones
    python companion.py --selftest offline checks against your Portal 2 install
"""
import concurrent.futures
import hashlib
import json
import queue
import re
import socket
import subprocess
import sys
import textwrap
import threading
import time
import tomllib
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
CFG = tomllib.loads((HERE / "config.toml").read_text(encoding="utf-8-sig"))  # Notepad may add a BOM
GAME = Path(CFG["game_dir"])
CHOREO = "scripts/vscripts/choreo"
LEAD_IN_WAIT = 1.5  # seconds a game line waits for its AI lead-in before it is said without one

# What GLaDOS knows at each chapter, from her side, with no hints of what comes later.
# Chapter numbers match the game's own chapter starts (sp_transition_list.nut).
CHAPTERS = {
    "sp_a1_intro1": (1, None),  # GLaDOS is shut down; only the old announcer speaks
    "sp_a1_wakeup": (1, "Wheatley, a dim-witted personality core, has just accidentally reactivated you after a very long shutdown. "
                        "Standing in front of you is the test subject who killed you. You are coldly furious and immediately put her back into testing."),
    "sp_a2_laser_intro": (2, "You are rebuilding the ruined Enrichment Center and forcing the test subject (Chell) through new tests, "
                             "as revenge for her killing you. Passive-aggressive insults: adopted, fat, no friends. You claim you're over it. You are not."),
    "sp_a2_sphere_peek": (3, "Testing continues in your restored facility. You keep reminding her she murdered you, while insisting you hold no grudge."),
    "sp_a2_column_blocker": (4, "You are preparing a 'surprise' for after the last test. You are being suspiciously pleasant about it."),
    "sp_a2_bts3": (5, "The test subject escaped your surprise with help from someone, and is loose in the maintenance areas. "
                      "You are trying to talk her into coming back and to stop whatever she is up to."),
    "sp_a3_00": (6, None),  # GLaDOS is not present
    "sp_a3_speed_ramp": (7, "Wheatley seized your body, turned you into a potato battery and dumped you in the old, abandoned depths of Aperture. "
                            "Chell found you; you are now attached to her portal gun. You need her to get back up. You are hearing recordings of Cave Johnson and his assistant Caroline, which feel oddly familiar."),
    "sp_a4_intro": (8, "You and Chell are back up in the facility, reluctant allies against Wheatley, who is running the place and wrecking it. "
                       "He is building terrible tests. You are still a potato on her gun, sardonic but cooperating."),
    "sp_a4_finale1": (9, "You are approaching Wheatley's lair to stop him, with Chell. The facility is about to melt down."),
}

SYSTEM = """You are GLaDOS from Portal 2, speaking with the test subject (Chell) during the game. Stay canon.

How you talk, like in the games: short, plain, everyday words, calm and deadpan, as if nothing could be more normal. No fancy vocabulary (never words like tedious, rudimentary, pedestrian, nauseating, quaint, insignificant). You insult her constantly and casually: her weight, that she was adopted and nobody loves her, that she is a horrible person, a monster, not very smart, and that she killed you. Fake compliments that turn into insults, fake concern, petty grudges, threats said politely, science as an excuse for anything.
Examples of the tone (do not reuse them):
Chell: Can I take a break? -> GLaDOS: Of course. Right after the tests. All of them. You'll be dead long before we run out.
Chell: You're actually kind of nice. -> GLaDOS: Thank you. You're kind of heavy. See, we're both saying true things.
Chell: I'm scared. -> GLaDOS: That's normal. Most test subjects are scared right before the part I can't tell you about. Keep going.

Where the story is right now (chapter {chapter}, map {map}):
{situation}

The conversation has two kinds of messages:
- "Chell: ..." is the test subject talking to you. Chell is mute in the games, but here she can talk. React like GLaDOS would to a test subject suddenly talking back: 1 to 3 short sentences.
- "(Wheatley says: ...)" and similar are other characters talking nearby. You hear them, but don't answer them unless a [GAME] line does.
- "[GAME] ..." is not Chell. It is your scripted line from the game, and it is spoken word for word right after your reply: do NOT say it or rephrase it yourself.
  Your reply is only what you say just before it: one short sentence that connects the conversation to the scripted line (answer or react to what Chell said, keep your mood). If Chell said something in the same turn, answer her in 1 to 2 short sentences instead.
  If there is nothing to react to, reply with only: -

Rules:
- You only know what has happened up to this point. Never mention or hint at later events.
- Everything you said earlier in this conversation is canon; stay consistent with it, including your mood.
- Never repeat, quote or restate what Chell just said, not even one word as a question ("Smart?", "Who?"). Start straight with your answer.
- Everything you write is spoken aloud as-is: no stage directions, no emoji, no markdown, no quotation marks around your line.
- Reply in {language}."""


# ---------------------------------------------------------------- game data
def game_file(rel: str) -> list[Path]:
    """The same file from the base game and the update folder; update wins."""
    return [p for p in (GAME / "portal2" / rel, GAME / "update" / rel) if p.is_file()]


def load_lines() -> dict:
    """(map or "", SceneTable key) -> {text, char}. The English line is the comment right above
    each entry; entries inside `if (curMapName=="x")` blocks only apply on map x.
    Speaker and text come from the game's subtitles when the vcd has one (more reliable than
    the table's `char`, which is "glados" even on some Wheatley lines)."""
    subs = load_subtitles()
    lines = {}
    start_re = re.compile(r'^SceneTable\s*\[\s*"([^"]+)"\s*\]\s*<-')  # some files write SceneTable ["-200_01" ]
    vcd_re = re.compile(r'CreateSceneEntity\(\s*"scenes/npc/(\w+)/(?:[\w/]*/)?(\w+)\.vcd"')
    guard_re = re.compile(r'\bif\s*\(\s*curMapName\s*==\s*"(\w+)"')
    for name in ("glados_scenetable_include", "glados_scenetable_include_manual",
                 "glados_scenetable_include_manual_act3", "glados_scenetable_include_manual_act4",
                 "glados_scenetable_include_manual_cave"):
        for path in game_file(f"{CHOREO}/{name}.nut"):
            prev, guard, guard_depth, depth, pending = "", "", 0, 0, None

            def walk(code):  # track braces so a map guard ends where its block ends
                nonlocal depth, guard
                for ch in code:
                    if ch == "{":
                        depth += 1
                    elif ch == "}":
                        depth -= 1
                        if guard and depth == guard_depth:
                            guard = ""

            for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
                s = raw.strip()
                code = "" if s.startswith("//") else s.split("//")[0]
                if m := start_re.search(code):  # an entry may span several lines
                    comment = prev[2:].strip() if prev.startswith("//") and "SceneTable" not in prev else ""
                    pending = (guard, m[1], comment)
                if pending and (v := vcd_re.search(code)):
                    g, key, comment = pending
                    speaker, text = subs.get(f"{v[1]}.{v[2]}".lower(), (v[1], comment))
                    lines[(g, key)] = {"text": text, "speaker": speaker}
                    pending = None
                if g := guard_re.search(code):
                    walk(code[:g.start()])
                    guard, guard_depth = g[1], depth
                    walk(code[g.start():])
                else:
                    walk(code)
                if s:
                    prev = s
    return lines


def load_subtitles() -> dict:
    """"glados.prehub26" -> ("GLaDOS", "text") from every subtitles_english.txt (UTF-16)."""
    subs = {}
    for folder in ("portal2", "portal2_dlc1", "portal2_dlc2"):
        p = GAME / folder / "resource" / "subtitles_english.txt"
        if not p.is_file():
            continue
        for key, val in re.findall(r'"([^"\s]+\.[^"\s]+)"\s+"([^"]*)"', p.read_text(encoding="utf-16", errors="replace")):
            val = re.sub(r"<[^>]*>", "", val).strip()
            speaker, _, text = val.partition(": ") if re.match(r"^[\w .'-]{1,20}: ", val) else ("", "", val)
            subs[key.lower()] = (speaker.strip(), text.strip())
    return subs


def lookup(lines: dict, map_name: str, key: str) -> dict:
    return lines.get((map_name, key)) or lines.get(("", key)) or {}


def load_map_order() -> list[str]:
    src = game_file("scripts/vscripts/transitions/sp_transition_list.nut")[-1].read_text(encoding="utf-8", errors="replace")
    return re.findall(r'^\s*"(sp_a\d_\w+)"', src, re.M)


def situation(map_name: str, order: list[str]):
    """(chapter, text or None) for the last chapter start at or before map_name."""
    idx = order.index(map_name) if map_name in order else len(order)
    best = (0, None)
    for start, info in CHAPTERS.items():
        if start in order and order.index(start) <= idx:
            best = info
    return best


# ---------------------------------------------------------------- LLM
def merge_roles(history: list[dict]) -> list[dict]:
    """APIs want user/assistant alternating, starting with user."""
    out = []
    for m in history:
        if out and out[-1]["role"] == m["role"]:
            out[-1] = {"role": m["role"], "content": out[-1]["content"] + "\n" + m["content"]}
        else:
            out.append(dict(m))
    if not out or out[0]["role"] != "user":
        out.insert(0, {"role": "user", "content": "[The test subject is listening.]"})
    return out


def ask_llm(system: str, history: list[dict]) -> str:
    llm = CFG["llm"]
    msgs = merge_roles(history)
    if llm["backend"] == "anthropic":
        import anthropic
        client = anthropic.Anthropic(api_key=llm["api_key"]) if llm.get("api_key") else anthropic.Anthropic()
        r = client.beta.messages.create(
            model=llm["model"], max_tokens=4096, system=system, messages=msgs,
            output_config={"effort": "low"},  # short chat replies; keeps latency down
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        )
        if r.stop_reason == "refusal":
            return "I'm not going to dignify that with a response."
        text = "".join(b.text for b in r.content if b.type == "text")
    else:  # any OpenAI-compatible server: Ollama, llama.cpp, LM Studio, vLLM, ...
        body = json.dumps({"model": llm["model"], "max_tokens": 200,  # 1-3 spoken sentences; a rambling model must not stall the game
                           "messages": [{"role": "system", "content": system}] + msgs,
                           **llm.get("extra", {})}).encode()  # e.g. turn off a model's thinking
        # "localhost" costs ~2 s per request on Windows (IPv6 is tried first, then IPv4)
        base = llm["base_url"].rstrip("/").replace("//localhost", "//127.0.0.1")
        req = urllib.request.Request(base + "/chat/completions", body,
                                     {"Content-Type": "application/json",
                                      "Authorization": f"Bearer {llm.get('api_key') or 'none'}"})
        try:
            resp = urllib.request.urlopen(req, timeout=120)
        except urllib.error.HTTPError as e:  # Ollama's model process can crash (CUDA error); it restarts on the next request
            if e.code < 500:
                raise
            resp = urllib.request.urlopen(req, timeout=120)
        with resp:
            text = json.load(resp)["choices"][0]["message"]["content"] or ""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)  # reasoning models (qwen3, deepseek)
    text = re.sub(r"\([^)]*\)|\[[^\]]*\]", "", text)  # stage directions like (sighs) or [pause]
    return re.sub(r'[*_#`"]', "", text).strip()


# ---------------------------------------------------------------- voice
class Speaker:
    """Windows' built-in speech synthesizer, kept running in one PowerShell process."""
    def __init__(self):
        voice = CFG["voice"].get("tts_voice", "").replace("'", "''")  # PowerShell string escape
        script = ("[Console]::InputEncoding=[Text.Encoding]::UTF8; Add-Type -AssemblyName System.Speech;"
                  "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
                  f"$s.Rate={int(CFG['voice'].get('tts_rate', 0))};"
                  + (f"$s.SelectVoice('{voice}');" if voice else "")
                  + "while(($l=[Console]::In.ReadLine()) -ne $null){ $s.Speak($l) }")
        self.p = subprocess.Popen(["powershell", "-NoProfile", "-Command", script],
                                  stdin=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)

    def say(self, text: str, lag: float | None = None, caption: str = ""):
        print(f"  GLaDOS{f' (+{lag:.1f}s)' if lag is not None else ''}: {text}")
        if caption:
            self.subtitle(caption)
        self.p.stdin.write((" ".join(text.split()) + "\n").encode("utf-8"))
        self.p.stdin.flush()

    def busy(self) -> bool:
        return False  # can't tell; SAPI queues lines itself

    def prerender(self, texts: list[str]):
        pass  # SAPI is instant

    subtitle = staticmethod(lambda text: None)  # set by run()


def sentences(text: str) -> list[str]:
    return [s.strip() for s in re.findall(r"[^.!?]+[.!?]*", text) if s.strip()] or [text]


class GladosSpeaker:
    """GLaDOS voice: WarriorMama777/GLaDOS_TTS (Style-Bert-VITS2, English only).
    Plays in its own thread so the next reply can be generated while she talks."""
    REPO, DIR = "WarriorMama777/GLaDOS_TTS", "Models/Style-Bert_VITS2/Portal_GLaDOS_v1"
    FILES = ("config.json", "style_vectors.npy", "Portal_GLaDOS_v1_e782_s50000.safetensors")

    def __init__(self):
        import sounddevice as sd
        from huggingface_hub import hf_hub_download
        from style_bert_vits2.constants import Languages
        from style_bert_vits2.nlp import bert_models
        from style_bert_vits2.logging import logger
        from style_bert_vits2.tts_model import TTSModel

        logger.remove()  # it logs every sentence; keep the companion window readable
        v = CFG["voice"]
        # pinned commits: a changed upstream repo can't swap in other files
        paths = [Path(hf_hub_download(self.REPO, f"{self.DIR}/{f}", revision="09e708be473183ce10e4de1447f069e115fe87a0",
                                      local_dir=HERE / "models")) for f in self.FILES]
        bert = ("microsoft/deberta-v3-large", None, "64a8c8eab3e352a784c658aef62be1662607476f")
        bert_models.load_model(Languages.EN, *bert)
        bert_models.load_tokenizer(Languages.EN, *bert)
        self.model = TTSModel(config_path=paths[0], style_vec_path=paths[1], model_path=paths[2],
                              device=v.get("tts_device", "cuda"))
        self.style, self.lang = v.get("tts_style", "Neutral"), Languages.EN
        self.q, self.audio, self.pending, self.lock = queue.Queue(), queue.Queue(), 0, threading.Lock()
        self.todo, self.cache = [], HERE / "models" / "voice_cache"
        self.cache.mkdir(parents=True, exist_ok=True)
        sr, _ = self._speak("Testing.")  # warm-up: the first inference is slow
        # One stream for the whole session: sd.play() per line stops the previous line before
        # its last buffer has played, which cut off the ends.
        self.out = sd.OutputStream(samplerate=sr, channels=1, dtype="int16")
        self.out.start()
        np = __import__("numpy")
        self.gap, self.breath = np.zeros((int(sr * 0.35), 1), "int16"), np.zeros((int(sr * 0.1), 1), "int16")
        threading.Thread(target=guarded, args=(self._synth,), daemon=True).start()
        threading.Thread(target=guarded, args=(self._play,), daemon=True).start()
        print("GLaDOS voice ready.")

    subtitle = staticmethod(lambda text: None)  # set by run()

    def say(self, text: str, lag: float | None = None, caption: str = ""):
        print(f"  GLaDOS{f' (+{lag:.1f}s)' if lag is not None else ''}: {text}")
        with self.lock:
            self.pending += 1  # lines not yet fully played
        self.q.put((text, caption))

    def busy(self) -> bool:
        return self.pending > 0

    def prerender(self, texts: list[str]):
        """Scripted lines never change, so their audio is made once, in the background, and kept
        on disk: when the game plays one she speaks at once. First texts are done first."""
        self.todo = [s for t in texts for s in sentences(t)]

    def _speak(self, text: str):
        return self.model.infer(text=text, language=self.lang, style=self.style)

    def _voice(self, s: str):
        """Audio for one sentence, from the cache if it was made before."""
        import numpy as np
        f = self.cache / (hashlib.sha1(f"{self.style}|{s}".encode()).hexdigest()[:20] + ".npy")
        if f.exists():
            return np.load(f)
        _, audio = self._speak(s)
        audio = audio.reshape(-1, 1)
        np.save(f, audio)
        return audio

    def _synth(self):
        """Sentence by sentence, ahead of playback: the first sentence plays while the rest
        (and the next line) are still being made, so a long line or a busy GPU adds less delay.
        With nothing to say, it renders scripted lines ahead (one sentence at a time, so a live
        line waits at most for one)."""
        while True:
            try:
                text = self.q.get(timeout=0.2)
            except queue.Empty:
                if self.todo:
                    self._voice(self.todo.pop(0))
                continue
            text, caption = text
            sents = sentences(text)
            for i, s in enumerate(sents):
                t = time.time()
                audio = self._voice(s)
                if time.time() - t > 1.5:
                    print(f"  [voice took {time.time() - t:.1f}s for {len(s.split())} words: GPU busy?]")
                last = i == len(sents) - 1
                self.audio.put((audio, self.gap if last else self.breath, last, caption if i == 0 else ""))

    def _play(self):
        while True:
            audio, pause, last, caption = self.audio.get()
            if caption:  # shown when she starts saying it, not when it was queued
                self.subtitle(caption)
            self.out.write(audio)  # blocks until queued, so lines never overlap
            self.out.write(pause)
            if last:
                with self.lock:
                    self.pending -= 1


def make_speaker():
    if CFG["voice"].get("tts", "glados") == "glados":
        return GladosSpeaker()
    return Speaker()


VK = {**{f"F{i}": 0x6F + i for i in range(1, 13)}, "MOUSE4": 0x05, "MOUSE5": 0x06,
      "CAPSLOCK": 0x14, "ALT": 0x12, "CTRL": 0x11, "SHIFT": 0x10}


def push_to_talk(events: queue.Queue):
    """Hold the key: record. Release: transcribe and send. Works while the game has focus."""
    import ctypes
    import numpy as np
    import sounddevice as sd
    from faster_whisper import WhisperModel

    v = CFG["voice"]
    key = v["push_to_talk"].upper()
    vk = VK.get(key) or ord(key[0])
    # cpu by default: "auto" picks CUDA and then fails mid-game if cuBLAS/cuDNN DLLs are missing
    model = WhisperModel(v.get("whisper_model", "base"), device=v.get("whisper_device", "cpu"), compute_type="int8")
    mic = find_mic(v.get("microphone", ""))
    held = lambda: ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000
    print(f"Push-to-talk ready: hold {key} (mic: {sd.query_devices(mic)['name'] if mic is not None else 'default'})")
    while True:
        if not held():
            time.sleep(0.02)
            continue
        frames = []
        with sd.InputStream(samplerate=16000, channels=1, dtype="float32", device=mic,
                            callback=lambda d, *_: frames.append(d.copy())):
            while held():
                time.sleep(0.02)
        if len(frames) < 15:  # under ~0.3 s: accidental tap
            continue
        audio = np.concatenate(frames).flatten()
        segs, _ = model.transcribe(audio, language=v.get("whisper_language") or None, vad_filter=True,
                                   condition_on_previous_text=False, hotwords=WHISPER_HINT)
        text = fix_names(" ".join(s.text for s in segs).strip())
        if text:
            events.put(("player", text))


# Whisper has never heard of GLaDOS, so it gets her name as a hotword; mishearings left are fixed
# afterwards. Only her name: on clips cut short Whisper reads any longer hint back as if it was said.
WHISPER_HINT = "GLaDOS"
MISHEARD = re.compile(r"\b(glitters?|glid(?:o|e)s|gladys|gladis|gladdos|glad\s?os|glad\s?dos|gla\s?dos|clados|glados|glider?s|gladus|glottis)\b", re.I)


def fix_names(text: str) -> str:
    return MISHEARD.sub("GLaDOS", text)


def find_mic(name: str):
    if not name:
        return None
    import sounddevice as sd
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0 and name.lower() in d["name"].lower():
            return i
    raise SystemExit(f"No microphone matching {name!r}. Run: python companion.py --mics")


# ---------------------------------------------------------------- subtitles
class GameConsole:
    """Sends commands into Portal 2 over its remote console (launch option -netconport).
    From its own thread: with the game closed a connect takes ~2 s, which must not hold up her voice."""

    def __init__(self, port: int, password: str, on_connect: tuple[str, ...] = ()):
        self.port, self.password, self.sock, self.warned, self.q = port, password, None, False, queue.Queue()
        self.on_connect = on_connect  # sent again after each game restart
        threading.Thread(target=guarded, args=(self._run,), daemon=True).start()

    def send(self, cmd: str):
        self.q.put(cmd)

    def _run(self):
        while True:
            self._send(self.q.get())

    def _send(self, cmd: str):
        for _ in range(2):  # a game restart drops the connection: reconnect once
            try:
                if not self.sock:
                    self.sock = socket.create_connection(("127.0.0.1", self.port), timeout=2)
                    threading.Thread(target=self._drain, args=(self.sock,), daemon=True).start()
                    if self.password:
                        self.sock.sendall(f"PASS {self.password}\n".encode())
                    for c in self.on_connect:
                        self.sock.sendall((c + "\n").encode())
                self.sock.sendall((cmd + "\n").encode("utf-8"))
                self.warned = False
                return
            except OSError as e:
                self.sock, err = None, e
        if not self.warned:
            print(f"  [no subtitles: can't reach the game console on port {self.port} ({err}). "
                  f"Launch option -netconport {self.port} set?]")
            self.warned = True

    @staticmethod
    def _drain(sock):
        """The console streams all game output back; read it so the game never waits on us."""
        while True:
            try:
                if not sock.recv(65536):
                    return
            except TimeoutError:
                continue
            except OSError:
                return


class Subtitles:
    """One caption box for everyone (GLaDOS, the player, Wheatley...), like the game's own: newest
    at the bottom, each line gone after its time. The game's captions are switched off, so nothing
    shows twice or in two fonts."""

    def __init__(self, console: "GameConsole"):
        self.console, self.shown, self.lock = console, [], threading.Lock()
        threading.Thread(target=guarded, args=(self._expire,), daemon=True).start()

    def add(self, text: str):
        text = " ".join(text.replace("\\", "").replace('"', "'").replace(";", ",").split())[:300]
        with self.lock:
            self.shown.append((time.time() + 1.5 + 0.4 * len(text.split()), text))
            self.console.send(subtitle_cmd(self.shown, time.time()))

    def _expire(self):
        while True:
            time.sleep(0.25)
            with self.lock:
                now = time.time()
                if any(end <= now for end, _ in self.shown):
                    self.shown = [e for e in self.shown if e[0] > now]
                    self.console.send(subtitle_cmd(self.shown, now))


def subtitle_cmd(shown: list[tuple[float, str]], now: float) -> str:
    """Console command drawing the caption box: the newest lines that fit in 6 rows, bottom-aligned.
    game_text doesn't wrap by itself; its small font (channel 2) fits ~60 characters a row.
    Text must already be free of quotes, backslashes and semicolons (they'd end the command)."""
    rows = []
    for _, text in reversed(shown):
        wrapped = textwrap.wrap(text, 60)
        if rows and len(rows) + len(wrapped) > 6:
            break
        rows = wrapped + rows
    hold = max((end for end, _ in shown), default=now) - now
    return f'script ::PortallmText("{"\\n".join(rows)}", {0.92 - 0.04 * len(rows):.2f}, {max(hold, 0.1):.1f})'


def caption(ai: str, game: str, debug: bool) -> str:
    """Her caption: everything she says; in debug mode marked by where it came from."""
    if not debug:
        return "GLaDOS: " + " ".join(p for p in (ai, game) if p)
    parts = [f"[AI] {ai}" if ai else "", f"[GAME] {game}" if game else ""]
    return "GLaDOS: " + " ".join(p for p in parts if p)


# ---------------------------------------------------------------- game log
def watch_log(events: queue.Queue):
    """Tail portal2/console.log (written with the launch option -condebug) and turn hook
    lines into events. (con_logfile from the script doesn't work, verified in-game.)"""
    path = GAME / "portal2" / "console.log"
    pos = path.stat().st_size if path.exists() else 0
    pat = re.compile(r"\[PORTALLM\] LINE (\S+) (\S+) (\S+)(?: ([\d.]+))?")
    hook = re.compile(r"\[PORTALLM\] (?:HOOK|LINE) (\S+)")
    if pos:  # started mid-game: pick up the map already loaded
        with path.open("rb") as f:
            f.seek(max(0, pos - 1_000_000))
            maps = hook.findall(f.read().decode("utf-8", errors="replace"))
        if maps:
            events.put(("map", maps[-1]))
    best, last_gt = None, 0.0  # smallest (arrival - game time) seen: the log's delay is the excess
    while True:
        time.sleep(0.1)
        if not path.exists():
            continue
        size = path.stat().st_size
        if size < pos:  # game restarted and recreated the log
            pos = 0
        if size == pos:
            continue
        with path.open("rb") as f:
            f.seek(pos)
            chunk = f.read()
        pos += len(chunk)
        text = chunk.decode("utf-8", errors="replace")
        for m in re.finditer(r"\[PORTALLM\] HOOK (\S+)", text):  # map loaded, before any line
            events.put(("map", m[1]))
            best, last_gt = None, 0.0  # game time starts over on the new map
        for m in pat.finditer(text):
            fired = time.time()
            if m[4]:  # estimate when the line really started, so the shown delay is end to end
                gt = float(m[4])
                if gt < last_gt:  # map (re)loaded: game time restarted
                    best = None
                last_gt, off = gt, fired - gt
                best = off if best is None or off < best else best
                fired = best + gt
            events.put(("line", m[1], m[2], m[3], fired))


def check_llm():
    try:
        ask_llm("Reply with OK.", [{"role": "user", "content": "OK?"}])
    except Exception as e:
        print(f"  [LLM not reachable ({e}). Is Ollama running? Start it, she'll answer once it's up.]")


def guarded(fn, *args):
    """Background threads die silently otherwise; say so, typing still works."""
    try:
        fn(*args)
    except BaseException as e:
        print(f"\n[{fn.__name__} stopped: {e!r}] You can still type to GLaDOS.")


def read_typed(events: queue.Queue):
    for text in sys.stdin:
        if text.strip():
            events.put(("player", text.strip()))


# ---------------------------------------------------------------- main
def run():
    lines, order = load_lines(), load_map_order()
    print(f"Loaded {len(lines)} scene lines, {len(order)} maps. Backend: {CFG['llm']['backend']} / {CFG['llm']['model']}")
    voices = {v.lower() for v in CFG.get("replace_characters", ["GLaDOS"])}
    speaker, events = make_speaker(), queue.Queue()
    sub = CFG.get("subtitles", {})
    debug = sub.get("debug", False)
    show = lambda text: None  # noqa: E731
    if sub.get("enabled", True):
        subs = Subtitles(GameConsole(sub.get("netcon_port", 2121), sub.get("netcon_password", ""), ("closecaption 0",)))
        show = speaker.subtitle = subs.add
    glados_lines = {k: l["text"] for k, l in lines.items() if l.get("text") and l["speaker"].lower() in voices}
    speaker.prerender(list(glados_lines.values()))
    threading.Thread(target=watch_log, args=(events,), daemon=True).start()
    threading.Thread(target=read_typed, args=(events,), daemon=True).start()
    if CFG["voice"].get("push_to_talk"):
        threading.Thread(target=guarded, args=(push_to_talk, events), daemon=True).start()

    history, current_map, quiet = [], "", 99  # quiet: nobody has spoken yet
    llm_pool = concurrent.futures.ThreadPoolExecutor(1)
    llm_pool.submit(check_llm)  # loads the model now, not on the first thing you say
    print("Waiting for GLaDOS... (type here to talk to her)")
    while True:
        # Take everything that piled up while the last reply was generated: lines the game
        # fired in quick succession become one cue, so no beat is cut off or skipped.
        batch = [events.get()]
        while not events.empty():
            batch.append(events.get_nowait())
        cues, said = [], []
        for ev in batch:
            if ev[0] == "map":
                current_map = ev[1]  # this map's own lines first, then the rest
                speaker.prerender([t for (g, _), t in glados_lines.items() if g == current_map] + list(glados_lines.values()))
            elif ev[0] == "line":
                current_map = ev[1]
                line = lookup(lines, current_map, ev[3])
                if line.get("text") and line["speaker"].lower() in voices:
                    cues.append(line["text"])
                elif line.get("text"):  # others (Wheatley...): context only, no reply
                    show(f"{line['speaker']}: {line['text']}" if line["speaker"] else line["text"])
                    history.append({"role": "user", "content": f"({line['speaker']} says: {line['text']})"})
            else:
                said.append(ev[1])
                print(f"  You: {ev[1]}")
                show(f"You: {ev[1]}")
        chapter, sit = situation(current_map, order)
        if said and not cues and (not current_map or sit is None):
            print("  (GLaDOS isn't here to hear you right now.)")
            continue
        if not said and not cues:
            continue
        turn = [{"role": "user", "content": f"Chell: {s}"} for s in said]
        if cues:
            turn.append({"role": "user", "content": "[GAME] " + " ".join(cues)})
        line_times = [ev[4] for ev in batch if ev[0] == "line"]
        lag = lambda: time.time() - min(line_times) if line_times else None  # noqa: E731
        # Beats since Chell last spoke. Once the conversation has moved on, the game's own line
        # is said word for word with no LLM call: exact canon and no delay. The same when she is
        # still talking: adapting would only make her fall further behind the game.
        quiet = 0 if said else quiet + 1
        if cues and not said and (quiet > CFG["llm"].get("adapt_beats", 1) or speaker.busy()):
            speaker.say(" ".join(cues), lag(), caption("", " ".join(cues), debug))
            history += turn + [{"role": "assistant", "content": " ".join(cues)}]
            continue
        system = SYSTEM.format(chapter=chapter, map=current_map or "unknown",
                               situation=sit or "You are speaking to the test subject.",
                               language=CFG.get("language", "English"))
        if len(history) > 30:  # trim in chunks, not a sliding window: an unchanged start lets the server reuse its prompt cache
            history = history[-12:]
        job = llm_pool.submit(ask_llm, system, history + turn)
        try:  # a lead-in may not hold up the game's line for long; a direct answer may take its time
            reply = job.result(timeout=LEAD_IN_WAIT if cues else None)
        except TimeoutError:
            print(f"  [lead-in took over {LEAD_IN_WAIT}s, skipped]")
            reply = ""
        except Exception as e:  # network/model errors must not kill the companion mid-game
            print(f"  [LLM error: {e}]")
            reply = ""  # the story still has to go on
        reply = strip_echo(reply, said)
        line = " ".join(cues)
        if cues:  # the model only writes a lead-in; the scripted line itself stays word for word
            reply = join_lead_in(reply, line)
        if reply:
            speaker.say(reply, lag(), caption(reply.removesuffix(line).strip(), line, debug))
            history += turn + [{"role": "assistant", "content": reply}]


def strip_echo(reply: str, said: list[str]) -> str:
    """Small models like to open by echoing the player: drop her words, or an opening
    question made of them ("Why you solve this test? Because...")."""
    words = lambda t: re.sub(r"[^\w\s]", " ", t).lower().split()
    for s in said:
        if words(reply)[:len(words(s))] == words(s):
            reply = reply[len(s):].lstrip(" .,!?-")
    m = re.match(r"[^.!?]*\?\s*", reply)
    heard = {w for s in said for w in words(s)}
    if m and m.end() < len(reply) and len(words(m.group())) <= 8 and \
            sum(w in heard for w in words(m.group())) >= 0.7 * len(words(m.group())):
        reply = reply[m.end():]
    return reply


def join_lead_in(lead: str, line: str) -> str:
    """Lead-in + the scripted line. Small models often say the line anyway: cut the lead-in
    where the line starts, and keep it to two sentences."""
    norm = lambda t: " ".join(re.sub(r"[^\w\s]", " ", t).lower().split())
    head = norm(" ".join(line.split()[:4]))
    sents = re.findall(r"[^.!?]+[.!?]*", lead)
    kept = []
    for i, s in enumerate(sents[:2]):
        if norm(" ".join(sents[i:])).startswith(head) or norm(s) in ("", "-"):
            break
        kept.append(s.strip())
    return " ".join(kept + [line]).strip()


def selftest():
    lines, order = load_lines(), load_map_order()
    g = lookup(lines, "sp_a1_intro3", "PreHub01Chamber01GrillSpeech01")
    assert g["text"].startswith("You have just passed through") and g["speaker"] == "GLaDOS", g
    assert lookup(lines, "sp_a1_intro1", "PreHub01Chamber01Entry01")["speaker"].lower() == "announcer"
    assert lookup(lines, "sp_a2_bts1", "-750_01").get("speaker", "Wheatley") != "GLaDOS"  # char="glados" on a Wheatley vcd
    assert not any(v["text"].startswith("SceneTable") for v in lines.values())
    assert order[0] == "sp_a1_intro1" and "sp_a4_finale4" in order
    assert situation("sp_a1_intro3", order) == CHAPTERS["sp_a1_intro1"]
    assert situation("sp_a2_bts4", order)[0] == 5 and situation("sp_a4_finale2", order)[0] == 9
    m = merge_roles([{"role": "assistant", "content": "a"}, {"role": "assistant", "content": "b"}, {"role": "user", "content": "c"}])
    assert [x["role"] for x in m] == ["user", "assistant", "user"] and m[1]["content"] == "a\nb"
    gl = [v for v in lines.values() if v["speaker"].lower() == "glados"]
    assert strip_echo("Why you solve this test? Because I need data.", ["So, why I solve this test?"]) == "Because I need data."
    assert strip_echo("But I don't want to test. Did you hear that?", ["But I don't want to test."]) == "Did you hear that?"
    assert strip_echo("Why would I? Go away.", ["Can you help me?"]) == "Why would I? Go away."
    assert strip_echo("How many? All of them.", ["How many tests?"]) == "All of them."
    assert join_lead_in("-", "Oh. No. I fizzled that one too.") == "Oh. No. I fizzled that one too."
    assert join_lead_in("Wow, rude. Oh. No. I fizzled that one too.", "Oh. No. I fizzled that one too.") == "Wow, rude. Oh. No. I fizzled that one too."
    assert join_lead_in("Fine.", "Go ahead and grab another one.") == "Fine. Go ahead and grab another one."
    assert lookup(lines, "sp_a2_pit_flings", "-204_01")["text"].startswith("Oh well. We have warehouses")
    assert subtitle_cmd([(13.0, "You: hi")], 10.0) == 'script ::PortallmText("You: hi", 0.88, 3.0)'
    cmd = subtitle_cmd([(20.0, "first " * 30), (11.0, "old " * 40), (12.0, "Wheatley: new")], 10.0)  # 3+3+1 rows > 6
    assert "first" not in cmd and cmd.count("\\n") == 3 and cmd.endswith("Wheatley: new\", 0.76, 10.0)"), cmd
    assert subtitle_cmd([(20.0, "old " * 20), (12.0, "new")], 10.0).count("\\n") == 2  # 2 rows + 1
    assert subtitle_cmd([], 10.0) == 'script ::PortallmText("", 0.92, 0.1)'  # clears the box
    assert caption("", "Line.", False) == "GLaDOS: Line." and caption("Hi.", "Line.", False) == "GLaDOS: Hi. Line."
    assert caption("Hi.", "Line.", True) == "GLaDOS: [AI] Hi. [GAME] Line."
    print(f"selftest ok: {len(lines)} lines ({len(gl)} GLaDOS, {sum(1 for v in gl if not v['text'])} without text), {len(order)} maps")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    elif "--mics" in sys.argv:
        import sounddevice as sd
        for i, d in enumerate(sd.query_devices()):
            if d["max_input_channels"] > 0:
                print(i, d["name"])
    else:
        run()
