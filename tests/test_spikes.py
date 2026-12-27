"""Spike strips: the unit asks for spikes when the roadblock will have them, the warning names the side of the strip, a hit and a miss
are said once, and no line about spikes is said at a roadblock without them.
Run: python tests/test_spikes.py"""
import json
import sys
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "tools"))
import scanner as sc
import tag_lines

cfg = {**sc.DEFAULTS, **json.loads((HERE / "config.json").read_text())}
sc.say_log = lambda *a: None


def director():
    chatter, music = mock.MagicMock(), mock.MagicMock()
    music.pending, music.state = None, "heat"
    d = sc.Director(cfg, chatter, music)
    d.in_pursuit = d.begun = True
    d.heat = 5
    said = []
    d.say = lambda key, gap, steps, **k: said.append((k.get("label"), [(s.voice, s.action, s.tags) for s in steps]))
    return d, said


# the game's lines reach the handlers
for line, name in (("spikes planned", "spikes_planned"), ("spikes laid side=middle", "spikes_laid"), ("spikes hit", "spikes_hit"), ("spikes missed", "spikes_missed")):
    assert [n for rx, n in sc.PATTERNS if rx.search("[Scanner] " + line)] == [name], line
    assert hasattr(sc.Director, "on_" + name)

# asked for with the roadblock, once
d, said = director()
d.chatter.ready.return_value = True
d.on_spikes_planned()
d.on_roadblock_outlook("approved")
assert "=spikes" in d.chatter.enqueue.call_args[0][0][0].tags
d.on_roadblock_outlook("approved")
assert "=spikes" not in d.chatter.enqueue.call_args[0][0][0].tags

# the warning
d, said = director()
d.on_roadblock_layout()
d.on_spikes_laid("left")
d.on_roadblock()
assert said[0][0] == "roadblock ahead" and said[0][1][0][2][:2] == ("=spikes", "left"), said

# past the cars with the strip still ahead: nothing yet; then the hit, and no second word on the spin
said.clear()
d.on_roadblock_passed()
assert said == []
d.on_spikes_hit()
d.on_stunt({"kind": "spin"})
d.on_roadblock_passed()
assert [x[0] for x in said] == ["spikes hit"] and said[0][1][0][:2] == ("self", "ptspikestriphit"), said
d.heli = {"arrived": True}
heard = set()
for _ in range(80):
    said.clear()
    d.on_spikes_hit()
    heard.add(tuple(s[:2] for s in said[0][1]))
assert heard == {(("air", "ptspikestriphit"),), (("self", "ptspikestriphit"),), (("air", "ptspikestriphit"), ("other", "stuntspin")),
                 (("self", "ptspikestriphit"), ("other", "stuntspin"))}, heard

# an EMP: the unit that fired speaks of its miss; after a hit the spin is not said twice
d, said = director()
for rx, name in sc.PATTERNS:
    if (m := rx.search("[Scanner] emp missed id=34C3 model=912")):
        assert name == "emp"
        d.on_emp(*m.groups())
d.on_emp("hit", "34C3", "912")
d.on_stunt({"kind": "spin"})
assert [(x[0], x[1][0][1]) for x in said] == [("EMP missed", "ptempmissed"), ("EMP hit", "stuntspin")], said

d, said = director()
d.on_roadblock_layout()
d.on_spikes_laid("left")
d.on_roadblock()
said.clear()
d.on_spikes_missed()
d.on_roadblock_passed()
assert [x[0] for x in said] == ["spikes missed"], said

# the lines, when their transcripts are here
tags = sc.load_tags(cfg, HERE)
index = HERE / "lines_index.jsonl"
if tags and index.exists():
    text = {r["f"]: r["t"] for r in map(json.loads, index.read_text(encoding="utf-8").splitlines())}
    folder = [f for f in text if f.startswith("dispatch/roadblockdeployed/")]
    fits = lambda f, want: set(tags.get(f, ())) <= set(want)
    plain = [f for f in folder if fits(f, ("left",))]
    left = [f for f in folder if fits(f, ("spikes", "left")) and "spikes" in tags.get(f, ())]
    middle = [f for f in folder if fits(f, ("spikes", "middle")) and "spikes" in tags.get(f, ())]
    assert plain and not any("spike" in text[f].lower() or "1067" in text[f] for f in plain)
    assert len(left) >= 20 and len(middle) >= 15, (len(left), len(middle))
    assert not any("the right side" in text[f] or "on the right" in text[f] for f in left + middle)
    assert not any("spike" in t.lower() and "spikes" not in tags.get(f, ()) for f, t in text.items())
assert tag_lines.range_tags("roadblockdeployed", "copspeech.big372.mp3") == ["spikes", "right"]
print("ok")
