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
# Most Wanted's themes follow the felony level: levels 1 and 2 the first theme, then one theme a level up to the last
for n in (1, 2, 3, 4):
    for cat in ("heat", "intro"):
        touch("mwx", f"MWTheme{n}", cat, "default", f"{n}.mp3")
cfg3 = {"music_root_mostwanted": str(root / "mwx"), "music_set": "mostwanted", "theme": "random", "duck_volume": 0.3}
pm = sc.Music(cfg3, types.SimpleNamespace(pg=None)); pm.choose_theme()
want = {1: "MWTheme1", 2: "MWTheme1", 3: "MWTheme2", 4: "MWTheme3", 5: "MWTheme4", 6: "MWTheme4"}
for level, theme in want.items():
    pm.heat = level; assert pm.theme == theme, (level, pm.theme)
assert [p.name for p in pm.songs("heat")] == ["4.mp3"]
cfg3["theme"] = "MWTheme3"; pm = sc.Music(cfg3, types.SimpleNamespace(pg=None)); pm.choose_theme(); pm.heat = 6; assert pm.theme == "MWTheme3"   # a named theme stays
cfg3["theme"] = "random"; cfg3["music_set"] = "undercover"; cfg3["music_root_undercover"] = str(root / "mwx"); pm = sc.Music(cfg3, types.SimpleNamespace(pg=None)); assert not pm.progression
print("ok 2")
