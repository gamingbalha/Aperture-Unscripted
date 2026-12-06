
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

// One caption box for everyone (the game's own captions are switched off by the companion).
// The companion calls this over the remote console: script ::PortallmText("rows", y, holdtime)
::PortallmText <- function(msg, y, hold)
{
	local t = Entities.FindByName(null, "portallm_text")
	if (!t)
	{
		t = Entities.CreateByClassname("game_text")
		t.__KeyValueFromString("targetname", "portallm_text")
	}
	t.__KeyValueFromString("message", msg)
	t.__KeyValueFromString("x", "-1")  // centered
	t.__KeyValueFromString("y", y.tostring())
	t.__KeyValueFromString("color", "235 235 235")
	// the channel picks the font (tested at 2560x1440): 2 is small and thin; 0, 1, 4, 5 are bold
	// and cut off past ~53 characters a row; 3 is huge
	t.__KeyValueFromString("channel", "2")
	t.__KeyValueFromString("holdtime", hold.tostring())
	t.__KeyValueFromString("fadein", "0")  // redrawn on every new line: no flicker
	t.__KeyValueFromString("fadeout", "0.3")
	t.__KeyValueFromInt("spawnflags", 1)  // all players
	EntFireByHandle(t, "Display", "", 0, null, null)
}
