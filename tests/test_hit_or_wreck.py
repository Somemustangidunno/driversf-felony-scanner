"""A unit that was hit is checked again when the static before its line is over: wrecked by then, the unit-down line follows in place of
"he hit me"; the hit line itself does not wait for anything. A roll goes before routine talk. Run: python tests/test_hit_or_wreck.py"""
import json
import sys
import threading
import time
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import scanner as sc

cfg = {**sc.DEFAULTS, **json.loads((Path(__file__).resolve().parent.parent / "config.json").read_text())}
sc.say_log = lambda *a: None


def run(wreck_in=None, label=None):
    """The clips played after a hit; wreck_in: the clip (0 = the static) during which the game reports the wreck."""
    played = []
    lib, audio, music = mock.MagicMock(), mock.MagicMock(), mock.MagicMock()
    music.pending, music.state = None, "heat"
    c = sc.Chatter(cfg, lib, audio, music)
    c._clips = lambda step, used=frozenset(): (
        ([("fx", Path("static_under.mp3")), Path(step.action + ".mp3")] if step.under else [Path("static.mp3"), Path(step.action + ".mp3")]),
        "cop7",
    )
    c._wait = lambda *a: None
    d = sc.Director(cfg, c, music)
    d.in_pursuit = d.begun = True
    d.started_at = sc.now() - 100

    def play(clip, abort=None, limit=0.0):
        played.append(clip.stem)
        if len(played) - 1 == wreck_in:
            d.on_cop_wrecked("989", "AB")
        return not (abort and abort())

    audio.play_voice.side_effect = play
    threading.Thread(target=c.run, daemon=True).start()
    d.on_collision({"with": "cop", "resp": "player", "force": "15000", "model": "989", "id": "AB"})
    time.sleep(0.4)
    return played


assert run() == ["static", "rammed"], run()  # said at once
assert run(wreck_in=0) == ["static", "wreck"], run(wreck_in=0)  # down before the static is over
late = run(wreck_in=1)  # reported later: the unit-down line cuts in, as before
assert late[:2] == ["static", "rammed"] and late[2:] == ["wreck"], late

d = sc.Director(cfg, mock.MagicMock(), mock.MagicMock())
d.in_pursuit = d.begun = True
got = {}
d.say = lambda key, gap, steps, **k: got.update(k, key=key)
d.on_stunt({"kind": "roll"})
assert got["key"] == "stuntroll" and got["prio"] == sc.P_IMPORTANT and got["interrupt"], got
print("ok")
