"""NFS Heat's themes: their cooldown songs (in "escaped") play while the cops search, and go on through an escape that waits for
its repair (the Felony Rework's partial escape, cooldown_low with loop_low); the complete escape is quiet. Run:
python tests/test_music_heat_repair_wait.py"""
import importlib.util
import tempfile
import types
from pathlib import Path

spec = importlib.util.spec_from_file_location("sc", str(Path(__file__).resolve().parent.parent / "scanner.py"))
sc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sc)
sc.DRY = True
sc.say_log = lambda *a: None
root = Path(tempfile.mkdtemp())


def touch(*parts):
    p = root.joinpath(*parts)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x")


for level in (1, 4):
    touch("HeatNight", "heat", str(level), f"pursuit{level}a.mp3")
    touch("HeatNight", "escaped", str(level), f"cooldown{level}a.mp3")
m = sc.Music({"music_root_heat": str(root), "music_set": "heatnight", "theme": "random"}, types.SimpleNamespace(pg=None))
m.choose_theme()
assert m.escaped_is_cooldown()
m.heat = 4
m.go("cooldown_high")
assert m.pending == "cooldown_high" and [p.name for p in m.songs("cooldown_high")] == ["cooldown4a.mp3"]
m.state, m.pending = "cooldown_high", None  # the search's song is playing
m.loop_low = True  # escaped in a damaged car: the repair is pending
m.go("cooldown_low")
assert m.pending is None, m.pending  # the same songs: the one playing goes on, not started again
m.state = "idle"
m.go("cooldown_low")
assert m.pending == "cooldown_high", m.pending  # (out of the garage, still unrepaired: the cooldown songs come back)
m.state, m.pending = "cooldown_high", None
m.loop_low = False  # repaired: the escape is complete
m.go("escaped")
assert m.pending == "idle", m.pending
m.state, m.pending = "cooldown_high", None
m.go("cooldown_low")  # a cooldown without a repair wait: quiet, as before
assert m.pending == "idle", m.pending
print("ok")
