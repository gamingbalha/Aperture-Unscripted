"""Install / uninstall the Portallm game hook.

Builds <Portal 2>/portal2_dlc3/pak01_dir.vpk holding scripts/vscripts/choreo/glados.nut:
the game's own glados.nut plus game/portallm_hook.nut. No Valve file is modified.

    python install.py [--game "C:/.../Portal 2"] [--uninstall]
"""
import argparse
import shutil
import tempfile
from pathlib import Path

import vpk

DEFAULT_GAME = Path(r"C:\Program Files (x86)\Steam\steamapps\common\Portal 2")
HOOK = Path(__file__).parent / "game" / "portallm_hook.nut"
MOD_DIR = "portal2_dlc3"
REL = Path("scripts/vscripts/choreo/glados.nut")


def source_script(game: Path) -> Path:
    # update/ holds the newest patched copy; fall back to the base game
    for folder in ("update", "portal2"):
        p = game / folder / REL
        if p.is_file():
            return p
    raise SystemExit(f"glados.nut not found under {game}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--game", type=Path, default=DEFAULT_GAME)
    ap.add_argument("--uninstall", action="store_true")
    a = ap.parse_args()
    if not (a.game / "portal2.exe").is_file():
        raise SystemExit(f"Portal 2 not found at {a.game} (use --game)")

    mod = a.game / MOD_DIR
    if a.uninstall:
        if is_ours(mod):  # only delete a folder we created
            shutil.rmtree(mod)
            print("Removed", mod)
        else:
            print("Nothing to remove: no Portallm install in", mod)
        return

    if mod.exists() and not is_ours(mod):
        raise SystemExit(f"{mod} exists and is not ours; not touching it")
    # Packed as pak01_dir.vpk like Valve's DLC folders: a DLC folder of loose files breaks
    # all sound loading in Portal 2 ("File is missing from disk/repository").
    original = source_script(a.game).read_text(encoding="utf-8", errors="replace")
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / REL
        out.parent.mkdir(parents=True)
        out.write_text(original + "\n" + HOOK.read_text(encoding="utf-8"), encoding="utf-8")
        if mod.exists():
            shutil.rmtree(mod)
        mod.mkdir()
        pak = vpk.new(tmp)
        pak.version = 1  # what Portal 2 ships; the library defaults to v2
        pak.save(str(mod / "pak01_dir.vpk"))
    # The engine takes the sound index from the newest DLC folder; without a copy, every sound
    # fails with "File is missing from disk/repository".
    shutil.copytree(a.game / "portal2_dlc2" / "maps" / "soundcache", mod / "maps" / "soundcache")
    print("Installed hook to", mod / "pak01_dir.vpk")


def is_ours(mod: Path) -> bool:
    """Ours = only pak01_dir.vpk (holding just our glados.nut) and the copied sound cache."""
    if not mod.is_dir() or {f.name for f in mod.iterdir()} - {"pak01_dir.vpk", "maps"}:
        return False
    pak = mod / "pak01_dir.vpk"
    return pak.is_file() and list(vpk.open(str(pak))) == [REL.as_posix()]


if __name__ == "__main__":
    main()
