
// ---------------------------------------------------------------------------
// Portallm hook - appended to Valve's choreo/glados.nut by install.py.
// Scenes still play (map logic waits on their OnCompletion), only GLaDOS's
// voice is muted. Each line start is logged for the companion app.
// ---------------------------------------------------------------------------
SendToConsole("snd_setmixer gladosVO vol 0")
SendToConsole("snd_setmixer potatosVO vol 0")

function printldebug(arg)
{
	if (debug)
		printl(arg)
	// GladosPlayVcd prints this exact prefix right before it starts a vcd
	local tag = "===================Playing:"
	if (typeof arg == "string" && arg.find(tag) == 0)
	{
		// re-mute each line: maps can switch the active sound mixer
		SendToConsole("snd_setmixer gladosVO vol 0; snd_setmixer potatosVO vol 0")
		local key = arg.slice(tag.len())
		local chr = (key in SceneTable) ? SceneTable[key].char : "?"
		// game time lets the companion measure how late the console log arrives
		printl("[PORTALLM] LINE " + curMapName + " " + chr + " " + key + " " + Time())
	}
}
printl("[PORTALLM] HOOK " + curMapName)
