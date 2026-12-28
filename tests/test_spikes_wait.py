"""The report of a spike hit waits for a takeover announcement to end; the remark that he spins does not. Run: python tests/test_spikes_wait.py"""
import json
import sys
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import scanner as sc

config = HERE / "config.json"
cfg = {**sc.DEFAULTS, **(json.loads(config.read_text()) if config.exists() else {})}
sc.say_log = lambda *a: None
clock = [100.0]
sc.now = lambda: clock[0]
sc.nap = lambda seconds: clock.__setitem__(0, clock[0] + seconds)


class Done(Exception):
    pass


def heard(late):
    """What the talk thread itself says of a hit whose turn comes `late` s after it."""
    chatter, music = mock.MagicMock(), mock.MagicMock()
    music.pending, music.state = None, "heat"
    d = sc.Director(cfg, chatter, music)
    d.in_pursuit = d.begun = True
    asked = []
    d.say = lambda key, gap, steps, **k: asked.append((k["age"], steps))
    while not asked or len(asked[-1][1]) < 2:  # (the remark is made half the time)
        d.on_spikes_hit()
    age, steps = asked[-1]
    c = sc.Chatter.__new__(sc.Chatter)
    c.cv, c.hold, c.generation, c.current, c.audio = mock.MagicMock(), False, 0, None, mock.MagicMock()
    c.music, c.said_log = mock.MagicMock(), None
    c.cv.wait.side_effect, c.cv.__exit__.return_value = Done, False  # (a mock that swallows the exception loops for ever)
    c.queue = [{"steps": steps, "prio": sc.P_HIT, "born": clock[0], "max_age": age, "gen": 0, "label": "spikes hit", "abort": False, "yield": False, "unit": None}]
    said = []
    c._clips = lambda step, used=frozenset(): (said.append(step.action), ([Path("clip.mp3")], "cop1"))[1]
    clock[0] += late
    try:
        c._loop()
    except Done:
        pass
    return said


assert heard(1) == ["ptspikestriphit", "stuntspin"]
assert heard(20) == ["ptspikestriphit"]
assert heard(40) == []
print("OK")
