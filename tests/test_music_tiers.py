"""Music themes: "default" folders, or one folder per heat tier (Need for Speed Most Wanted's themes), the tier chosen by the felony
level (the nearest one the theme has); a theme folder given as the music root itself. Run: python tests/test_music_tiers.py"""
import importlib.util, tempfile, types
from pathlib import Path
spec = importlib.util.spec_from_file_location("sc", str(Path(__file__).resolve().parent.parent / "scanner.py"))
sc = importlib.util.module_from_spec(spec); spec.loader.exec_module(sc)
sc.DRY = True
root = Path(tempfile.mkdtemp())
def touch(*parts):
    p = root.joinpath(*parts); p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b"x")
for tier in (1, 2, 4):
    touch("mw", "heat", str(tier), f"t{tier}heat.mp3")
    touch("mw", "intro", str(tier), f"t{tier}intro.mp3")
    touch("mw", "cooldown", str(tier), "high", f"t{tier}high.mp3")
touch("mw", "busting", "1", "t1busting.mp3")
touch("plain", "heat", "default", "pursuit.mp3"); touch("plain", "intro", "default", "intro.mp3")
cfg = {"music_root": [str(root)], "theme": "mw", "theme_blacklist": []}
m = sc.Music(cfg, types.SimpleNamespace(pg=None))
assert m.themes == ["mw", "plain"], m.themes
m.choose_theme()
def names(state): return [p.name for p in m.songs(state)]
m.heat = 1; assert names("heat") == ["t1heat.mp3"]
m.heat = 2; assert names("heat") == ["t2heat.mp3"]
m.heat = 3; assert names("heat") == ["t2heat.mp3"], names("heat")   # 2 and 4 are equally near: the lower one
m.heat = 6; assert names("heat") == ["t4heat.mp3"]
m.heat = 4; assert names("cooldown_high") == ["t4high.mp3"] and names("cooldown_low") == []
assert m.has("busting") and not m.has("busted")
m.theme = "plain"; assert names("heat") == ["pursuit.mp3"] and not m.has("busting")
one = sc.Music({"music_root": str(root / "mw"), "theme": "random"}, types.SimpleNamespace(pg=None))  # the theme folder itself
assert one.themes == ["mw"], one.themes
print("ok")
# one folder per game: the game is the key's, not the theme name's
other = Path(tempfile.mkdtemp())
(other / "weirdname" / "heat" / "default").mkdir(parents=True); (other / "weirdname" / "intro" / "default").mkdir(parents=True)
cfg2 = {"music_root_undercover": str(other), "music_root_mostwanted": str(root / "mw"), "theme": "random"}
assert sc.available_music_sets(cfg2) == ["undercover", "mostwanted"], sc.available_music_sets(cfg2)
cfg2["music_set"] = "mostwanted"; assert sc.Music(cfg2, types.SimpleNamespace(pg=None)).themes == ["mw"]
cfg2["music_set"] = "undercover"; assert sc.Music(cfg2, types.SimpleNamespace(pg=None)).themes == ["weirdname"]
assert sc.available_music_sets({"music_root_mostwanted": str(root / "mw")}) == ["mostwanted"]
one_set = {"music_root_mostwanted": str(root / "mw")}
assert sc.ask_music_set("x.json", dict(one_set), "mostwanted")["music_set"] == "mostwanted"   # --music answers: no window
off = sc.ask_music_set("x.json", dict(one_set), "off")
assert off["music"] is False and off["music_set"] is None
assert sc.ask_music_set("x.json", {})["music_set"] is None   # no themes: no question
assert sc.ask_chatter("x.json", {}, "off")["chatter"] is False and sc.ask_chatter("x.json", {}, "on")["chatter"] is True
print("ok 2")
