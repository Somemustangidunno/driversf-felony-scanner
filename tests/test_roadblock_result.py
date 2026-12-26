"""The result of a roadblock is said when the game reports him past it: hit or missed, once, and its warning is dropped.
Run: python tests/test_roadblock_result.py"""
import json
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import scanner as sc

cfg = {**sc.DEFAULTS, **json.loads((Path(__file__).resolve().parent.parent / "config.json").read_text())}
sc.say_log = lambda *a: None


def director():
    chatter, music = mock.MagicMock(), mock.MagicMock()
    music.pending, music.state = None, "heat"
    d = sc.Director(cfg, chatter, music)
    d.in_pursuit = d.begun = True
    said = []
    d.say = lambda key, gap, steps, **k: said.append(k.get("label"))
    d.on_roadblock()
    said.clear()
    return d, said


d, said = director()
d.on_roadblock_passed()
d.on_roadblock_passed()
assert said == ["roadblock missed"], said
assert "roadblock ahead" in d.chatter.cancel_labels.call_args[0][0]

d, said = director()
d.cop_hit_t = sc.now() - 1
d.on_roadblock_passed()
assert said == ["roadblock hit"], said

assert any(name == "roadblock_passed" and rx.search("[Scanner] roadblock_passed") for rx, name in sc.PATTERNS)

# in the queue: it follows the clip being said of a less important talk, but never cuts the takeover
for label, prio, cut in (("roadblock requested, denied", sc.P_IMPORTANT, True), ("federal takeover", sc.P_CRITICAL, False)):
    c = sc.Chatter(cfg, mock.MagicMock(), mock.MagicMock(), mock.MagicMock())
    c.current = {"prio": prio, "label": label, "abort": False, "yield": False}
    c.enqueue([sc.Step("dispatch", "roadblockmissed")], sc.P_HIT, 6, "roadblock missed", True)
    assert (c.current["yield"], c.current["abort"]) == (cut, False), (label, c.current)
print("ok")
