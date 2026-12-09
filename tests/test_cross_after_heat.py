"""Cross announces himself only after the level and takeover lines are said. Run: python tests/test_cross_after_heat.py"""
import sys, json
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import scanner as sc

cfg = json.loads((Path(__file__).resolve().parent.parent / "config.json").read_text())
chatter, music = mock.MagicMock(), mock.MagicMock()
chatter.cross_keys = {"265@X"}
chatter.pending.return_value = True   # a level line is still queued
d = sc.Director(cfg, chatter, music)
d.in_pursuit = d.begun = True
said = []
d.say = lambda key, *a, **k: said.append(key)
t = [500.0]
sc.now = lambda: t[0]
d.on_car_joined("X", "265")
assert d.cross_said and said == []
t[0] += d.CROSS_WAIT + 0.1; d._cross_tick(t[0]); assert said == [], "level line still pending: he waits"
chatter.pending.return_value = False
t[0] += 0.5; d._cross_tick(t[0]); assert said == ["cross_in"], said
# a level line that never ends does not keep him quiet for ever
said.clear(); d.cross_due = t[0]; chatter.pending.return_value = True
t[0] += d.CROSS_WAIT_MAX + 1; d._cross_tick(t[0]); assert said == ["cross_in"], said
print("OK")
