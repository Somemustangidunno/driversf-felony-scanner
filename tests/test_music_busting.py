"""The busting song (Most Wanted's) plays out: nothing but the end of the pursuit cuts it, busted waits behind it, and without busted the
heat songs follow. Most Wanted's themes duck less under a spoken line. Run: python tests/test_music_busting.py"""
import importlib.util, tempfile, types
from pathlib import Path
spec = importlib.util.spec_from_file_location("sc", str(Path(__file__).resolve().parent.parent / "scanner.py"))
sc = importlib.util.module_from_spec(spec); spec.loader.exec_module(sc)
sc.DRY = True
sc.say_log = lambda *a: None
root = Path(tempfile.mkdtemp())
def touch(*parts):
    p = root.joinpath(*parts); p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b"x")
for cat in ("heat", "intro", "busting", "busted", "escaped", "transition"):
    touch("mw", cat, "1", f"{cat}.mp3")
touch("mw", "cooldown", "1", "high", "h.mp3"); touch("mw", "cooldown", "1", "low", "l.mp3")
touch("uc", "heat", "default", "p.mp3"); touch("uc", "intro", "default", "i.mp3")
def make(theme):
    m = sc.Music({"music_root_mostwanted": str(root / "mw"), "music_root_undercover": str(root / "uc"), "theme": theme, "duck_volume": 0.3}, types.SimpleNamespace(pg=None))
    m.choose_theme(); return m
m = make("mw")
def step(): m.tick()
m.go("heat"); step(); assert m.state == "heat"
m.go("busting"); step(); assert m.state == "busting"
m.go("heat"); m.go("transition"); m.go("cooldown_high"); step(); assert m.state == "busting", m.state      # nothing cuts it
m.go("busted"); step(); assert m.state == "busting" and m.after_busting == "busted"                         # busted waits
m.current_end = 0; step(); assert m.state == "busted", m.state                                              # ...and follows the song
m = make("mw"); m.go("busting"); step(); m.current_end = 0; step(); assert m.state == "heat"                   # a bust that did not happen: back to the heat songs
m = make("mw"); m.go("busting"); step(); m.go("escaped"); step(); assert m.state == "escaped"                  # the pursuit ends: not held
assert abs(make("mw")._duck_volume() - 0.45) < 1e-9 and make("uc")._duck_volume() == 0.3
print("ok")
# Most Wanted's heat songs carry the felony level in their names: t1heat2a (levels 1-2), t1heat3a (3), ... ; the other parts are not by level
for name in ("t1heat2a", "t1heat2b", "t1heat3a", "t1heat4a", "t1heat5a", "t1heat5b", "t1heat6a"):
    touch("mwx", "MWTheme1", "heat", "default", name + ".mp3")
for name in ("t1heat1a", "t1heat1b"):
    touch("mwx", "MWTheme1", "intro", "default", name + ".mp3")
cfg3 = {"music_root_mostwanted": str(root / "mwx"), "music_set": "mostwanted", "theme": "random", "duck_volume": 0.3, "heat_songs_by_level": True}
pm = sc.Music(cfg3, types.SimpleNamespace(pg=None)); pm.choose_theme()
def heat_names(level):
    pm.heat = level; return sorted(p.stem for p in pm.songs("heat"))
assert heat_names(1) == ["t1heat2a", "t1heat2b"] and heat_names(2) == ["t1heat2a", "t1heat2b"]
assert heat_names(3) == ["t1heat3a"] and heat_names(4) == ["t1heat4a"]
assert heat_names(5) == ["t1heat5a", "t1heat5b"] and heat_names(6) == ["t1heat6a"]
pm.heat = 1; assert sorted(p.stem for p in pm.songs("intro")) == ["t1heat1a", "t1heat1b"]   # not by level: any
touch("uc2", "uctheme9", "intro", "default", "i.mp3"); touch("uc2", "uctheme9", "heat", "default", "pursuit01.mp3"); touch("uc2", "uctheme9", "heat", "default", "pursuit02.mp3")
um = sc.Music({"music_root_undercover": str(root / "uc2"), "heat_songs_by_level": True}, types.SimpleNamespace(pg=None)); um.choose_theme(); um.heat = 5
assert len(um.songs("heat")) == 2      # a theme whose songs have no level in their names: all of them
cfg3["heat_songs_by_level"] = False; pm = sc.Music(cfg3, types.SimpleNamespace(pg=None)); pm.choose_theme(); pm.heat = 4   # off (the default): every heat song
assert len(pm.songs("heat")) == 7, len(pm.songs("heat"))
assert sc.DEFAULTS["heat_songs_by_level"] is False
print("ok 2")
