"""Lines fit the moment by what their codes mean: "again" only after a first time, a ram said by the cop who rams; a
suspect found a moment ago is not lost again at once; a clip comes again only when the others were heard.
Run: python tests/test_ten_codes.py"""
import json
import sys
import tempfile
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(HERE), str(HERE / "tools")]
import scanner as sc
import tag_lines as tl


def tags(action, text):
    return {t for t, rx in tl.RULES[action].items() if tl.matches(rx, text)}


assert tags("aggressive", "Let's get around this guy and roll into a 10-75. Stand by.") == set()                 # called for like any move
assert tags("aggressive", "All units fall back and tail him.") == {"fallback"}
assert tags("aggressive", "Hold your positions, do not fall back.") == set()
assert tags("aggressive", "Everybody hang back, this guy's all mine.") == set()
assert tags("aggressive", "Yeah, we're gonna try that again, stand by.") == {"again"}
assert tags("aggressive", "I say again, 10-39, stand by.") == {"strike"}
assert tags("requestbackup", "1044, repeat 1044.") == {"rhino"}

with tempfile.TemporaryDirectory() as folder:
    (Path(folder) / "cop3-transcript-user.txt").write_text("head\nuvsub.nfs undercover.cop3.aggressive.temp_part7 (2)=All units fall back and tail him.\n", encoding="utf-8")
    assert tl.transcripts(Path(folder)) == {"cop3/aggressive/temp_part7 (2).mp3": "All units fall back and tail him."}
    (Path(folder) / "cop1" / "wreck").mkdir(parents=True)
    for n in range(8):
        (Path(folder) / "cop1" / "wreck" / f"{n}.mp3").touch()
    lib = sc.Library(folder)
    first = [lib.pick("cop1", "wreck") for _ in range(8)]
    assert len(set(first)) == 8                                          # each once before any twice
    assert lib.pick("cop1", "wreck") in first[:2]                        # then one of those heard longest ago

cfg = json.loads((HERE / "config.json").read_text())
chatter, music = mock.MagicMock(), mock.MagicMock()
chatter.ready.return_value = True
chatter.hold = False
d = sc.Director(cfg, chatter, music)
t = [1000.0]
sc.now = lambda: t[0]
d.on_pursuit_start()
d.begun = d.in_pursuit = True
said = []
d.say = lambda key, cool, steps, **kw: said.append((key, steps))


def lose(seconds):
    said.clear()
    d.on_escaping_started()
    for _ in range(int(seconds * 2)):
        t[0] += 0.5
        d._losing_tick(t[0])
    d.on_escaping_stopped()
    return [k for k, _ in said]


t[0] += 60
assert lose(4) == ["losing", "regained"]
t[0] += 2
assert lose(4) == []                                                     # lost for a moment right after he was found: not said
t[0] += 2
assert lose(9) == ["losing", "regained"]                                 # gone for longer: said
t[0] += 60
assert lose(4) == ["losing", "regained"]

with mock.patch.object(sc.random, "random", return_value=0.4):
    assert d._move_in_tags(t[0]) == ()                                   # nobody has gone for him yet: no "again"
    d.searching = False
    said.clear()
    d.on_takedown("C1", "928")
    assert said[0][0] == "takedown" and said[0][1][0].tags == ("strike",)
    assert d._move_in_tags(t[0] + 10) == ("=again",)
    assert d._move_in_tags(t[0] + 60) == ()
d.chatter.cool = {}
for heat, want in ((3, ()), (4, ("=rhino",))):                            # rhinos are asked for from level 4, and dispatch answers about them
    d.heat, d.backup_asked, d.heli = heat, None, None
    d.st = {"t": t[0], "nearest": 200, "speed": 10, "damage": 0, "chasers": 1}
    said.clear()
    with mock.patch.object(sc.random, "random", return_value=0.1), mock.patch.object(sc.random, "choices", side_effect=lambda pool, weights: [p for p in pool if p[1] == "amb_backup"][:1]):
        d._ambient()
    assert [s.tags for s in said[0][1]] == [want, want], said
print("OK")
