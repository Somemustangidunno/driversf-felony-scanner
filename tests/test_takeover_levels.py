"""Who is announced at which felony level: the state units the first time at 3 or 4 (by the fast car's rule or reached in the chase),
the feds at 5 and up, a jump to 6 included. Run: python tests/test_takeover_levels.py"""
import json
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import scanner as sc

cfg = {**sc.DEFAULTS, **json.loads((Path(__file__).resolve().parent.parent / "config.json").read_text())}


def chase(*levels, rule=False, feds=False, cop=False):
    chatter, music = mock.MagicMock(), mock.MagicMock()
    music.pending, music.state = None, "heat"
    d = sc.Director(cfg, chatter, music)
    d.in_pursuit = d.begun = True
    d.feds_here = feds
    d.cop_mode = cop
    said = []
    d.say = lambda key, gap, steps, **k: said.append((k.get("label"), [s.action for s in steps]))
    if rule:
        d.on_state_rule()
    for n in levels:
        d.heat = n
        d._heat_chain(n)
    return said


def labels(*a, **k):
    return [label for label, _ in chase(*a, **k)]


assert labels(2, 3, 4, 5, 6) == ["heat 2", "state units", "heat 4", "federal takeover", "heat 6"], labels(2, 3, 4, 5, 6)
assert labels(4, rule=True) == ["state units"]
assert chase(4, rule=True)[0][1] == ["heat3", "heat4"]  # state units inbound, then level 4
assert labels(5) == ["federal takeover"] and labels(6) == ["federal takeover"]
assert labels(4, feds=True) == ["federal takeover"]
assert labels(5, 4) == ["federal takeover", "heat 4"]  # the feds command: no state units after them
# as the cop: the suspect's car brings the state units or the feds; a level reached by time alone is only reported
assert labels(3, rule=True, cop=True) == ["state units"] and labels(5, cop=True) == ["federal takeover"]
assert labels(2, 3, 4, cop=True) == ["heat 2", "heat 3", "heat 4"]
print("ok")
