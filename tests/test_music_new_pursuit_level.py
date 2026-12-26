"""A new pursuit's music starts at level 1, not at the last pursuit's level: after a felony 4 escape, a chase that opens before its
felony line (a fine prompt timing out) played the level 4 song for a moment. Run: python tests/test_music_new_pursuit_level.py"""
import json
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import scanner as sc

cfg = {**sc.DEFAULTS, **json.loads((Path(__file__).resolve().parent.parent / "config.json").read_text())}
chatter, music = mock.MagicMock(), mock.MagicMock()
music.pending, music.state = None, "idle"
d = sc.Director(cfg, chatter, music)
t = [1000.0]
sc.now = lambda: t[0]
d.say = lambda *a, **k: None
d.on_pursuit_start()
d.on_heat("4")
assert music.heat == 4
d.on_pursuit_over()
t[0] += 120  # long after: the end-of-pursuit window is over
d.on_pursuit_start()  # the next chase, before its felony line
assert music.heat == 1, music.heat
print("ok")
