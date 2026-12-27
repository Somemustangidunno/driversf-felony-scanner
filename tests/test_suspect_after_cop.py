"""A pursuit as the suspect soon after one as the cop has its music at once; the level lines the game prints as a cop pursuit ends start nothing.
Run: python tests/test_suspect_after_cop.py"""
import json
import sys
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import scanner as sc

cfg = {**sc.DEFAULTS, **json.loads((HERE / "config.json").read_text())}
t = [1000.0]
sc.now = lambda: t[0]


def after(seconds, *events):
    """What is asked of the music when these come so long after a cop pursuit."""
    chatter, music = mock.MagicMock(), mock.MagicMock()
    chatter.ready.return_value, chatter.hold = True, False
    music.pending, music.state = None, "idle"
    d = sc.Director(cfg, chatter, music)
    d.on_cop_start()
    t[0] += 60
    d.on_cop_end("escaped")
    asked = []
    d.want_music = asked.append
    t[0] += seconds
    for name, *args in events:
        getattr(d, "on_" + name)(*args)
    return asked, d.in_pursuit


chased = (("pursuit_start",), ("heat", 2))
assert after(39, *chased) == (["intro"], True)      # 2026-12-28: nothing until the next level, 21 s later
assert after(5, *chased) == (["intro"], True)
assert after(1, *chased) == ([], False)             # the end's own lines
assert after(20, ("heat", 1)) == ([], False)        # a level alone, within the quiet time
assert after(41, ("heat", 1)) == (["intro"], True)
print("OK")
