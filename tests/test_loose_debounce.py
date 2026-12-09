"""A part that hangs is said to hang only after LOOSE_DEBOUNCE seconds, and only if it still hangs; a part that falls off first is said to be gone.
Run: python tests/test_loose_debounce.py"""
import sys, json
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import scanner as sc

cfg = json.loads((Path(__file__).resolve().parent.parent / "config.json").read_text())
chatter, music = mock.MagicMock(), mock.MagicMock()
chatter.ready.return_value = True
chatter.hold = False
d = sc.Director(cfg, chatter, music)
d.on_pursuit_start(); d.begun = True; d.in_pursuit = True
bit = 19
d.panel_roles["928"] = {bit: next(iter(d.PANEL_PART))}
said = []
d.say = lambda key, cool, steps, **kw: said.append((key, kw.get("label")))
def reading(present16, m3):
    return f"1,65535,{present16},0,0,0,0,0,0,0,{m3},0,0"
t = [1000.0]
sc.now = lambda: t[0]
def panels(pv):
    d.on_panels("C1", "928", "S", "0.5", pv, pv, "0")
panels(reading(511, 0))            # baseline
panels(reading(511, 8))            # bit 19 hangs
d._loose_tick(t[0]); assert said == [], said                      # not yet
t[0] += d.LOOSE_DEBOUNCE + 0.1; d._loose_tick(t[0])
assert [k for k, _ in said if k.startswith("part:loose")], said   # still hanging: said
said.clear(); d.loose_wait.clear()
panels(reading(511, 0)); panels(reading(511, 8))                  # (a new hang after it was whole again)
panels(reading(503, 0))                                           # it falls off before the debounce is over
t[0] += d.LOOSE_DEBOUNCE + 0.1; d._loose_tick(t[0])
assert not [k for k, _ in said if k.startswith("part:loose")], said
assert [k for k, _ in said if k.startswith("part:gone")], said
print("OK")
