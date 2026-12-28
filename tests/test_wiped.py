"""Several units down and one left: he says that he is the last, once, and not while others are there. Lines_skip.txt blocks lines without
transcripts. Run: python tests/test_wiped.py"""
import json
import sys
import tempfile
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import scanner as sc

config = HERE / "config.json"
cfg = {**sc.DEFAULTS, **(json.loads(config.read_text()) if config.exists() else {})}
t = [1000.0]
sc.now = lambda: t[0]
sc.say_log = lambda *a: None


def chase(units, down, *, joins=0, heli=False, cop=False, gap=5):
    """What is said for the last unit after `down` of `units` are wrecked, `gap` s apart."""
    chatter, music = mock.MagicMock(), mock.MagicMock()
    chatter.active, chatter.hold, chatter.hit_was_wreck.return_value = [f"{n}@{n}" for n in range(units)], False, False
    music.pending, music.state = None, "heat"
    d = sc.Director(cfg, chatter, music)
    chatter.active[:] = [f"{n}@{n}" for n in range(units)]
    d.in_pursuit = d.begun = True
    d.cop_mode, d.searching = cop, False
    d.heli = {"arrived": True} if heli else None
    said = []
    d.say = lambda key, wait, steps, **k: said.append((key, steps))
    d.touch = lambda model: None
    for n in range(down):
        d.on_cop_wrecked(str(n), str(n))
        t[0] += gap
    chatter.active += [f"new{n}" for n in range(joins)]
    t[0] += 10
    if d.wiped_due and t[0] >= d.wiped_due:
        d._wiped_tick(t[0])
        assert not d.wiped_due
    return [(s[0].voice, s[0].tags) for key, s in said if key == "wiped"]


assert [sc.car_key(str(n), str(n)) for n in range(2)] == ["0@0", "1@1"]
assert chase(4, 3) == [("self", ("=wiped",))]
assert chase(4, 1) == [] and chase(5, 2) == []        # others are there
assert chase(2, 1) == []                              # one down is not everyone
assert chase(4, 3, joins=2) == []                     # new units have come by then
assert chase(3, 3) == [] and chase(3, 3, heli=True) == [("air", ("=wiped",))]  # nobody is left: only the helicopter can say it
assert chase(4, 3, cop=True) == [] and chase(4, 3, gap=70) == []

# the names of the lines to skip work without any transcript
with tempfile.TemporaryDirectory() as folder:
    skipped = sc.load_blocked(sc.DEFAULTS, Path(folder))
assert len(skipped) > 40 and all(name.count("/") == 2 for name in skipped)
print("OK")
