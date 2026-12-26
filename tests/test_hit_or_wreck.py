"""A hit that wrecks a unit is told as the wreck, not as a hit; other hits are told at once; a roll goes before routine talk.
Run: python tests/test_hit_or_wreck.py"""
import json
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import scanner as sc

cfg = {**sc.DEFAULTS, **json.loads((Path(__file__).resolve().parent.parent / "config.json").read_text())}


def run(force, wreck_after=None):
    chatter, music = mock.MagicMock(), mock.MagicMock()
    chatter.hold = False
    music.pending, music.state = None, "heat"
    clock = [1000.0]
    sc.now = lambda: clock[0]
    d = sc.Director(cfg, chatter, music)
    d.in_pursuit = d.begun = True
    d.started_at = 900.0
    said = []
    d.say = lambda key, gap, steps, **k: said.append((round(clock[0] - 1000.0, 1), k.get("label")))
    d.on_collision({"with": "cop", "resp": "player", "force": str(force), "model": "989", "id": "AB"})
    for i in range(1, 31):
        clock[0] = 1000.0 + i / 10
        if wreck_after is not None and abs(i / 10 - wreck_after) < 1e-6:
            d.on_cop_wrecked("989", "AB")
        d.tick(True)
    return [x for x in said if x[1] and ("rammed" in x[1] or "down" in x[1])]


assert run(1700) == [(0.0, "cop rammed by the suspect")], run(1700)
hard = run(15000)
assert len(hard) == 1 and "rammed" in hard[0][1] and 1.2 <= hard[0][0] <= 1.5, hard
assert run(15000, wreck_after=0.9) == [(0.9, "unit down")], run(15000, wreck_after=0.9)

d = sc.Director(cfg, mock.MagicMock(), mock.MagicMock())
d.in_pursuit = d.begun = True
got = {}
d.say = lambda key, gap, steps, **k: got.update(k, key=key)
d.on_stunt({"kind": "roll"})
assert got["key"] == "stuntroll" and got["prio"] == sc.P_IMPORTANT and got["interrupt"], got
print("ok")
