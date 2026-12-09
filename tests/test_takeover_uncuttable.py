"""A takeover report is not cut by a bullhorn line or Cross's arrival; other critical lines still cut a lower one. Run: python tests/test_takeover_uncuttable.py"""
import sys, threading
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import scanner as sc

c = sc.Chatter.__new__(sc.Chatter)
c.cfg, c.cv, c.queue, c.generation, c.air_on, c.cross_keys = {"chatter": True, "log": "x/Driver.log", "air_flag": "x"}, threading.Condition(), [], 0, False, set()
c.lib = None
def cur(label, prio):
    return {"steps": [], "prio": prio, "born": 0, "max_age": 99, "gen": 0, "label": label, "abort": False, "yield": False, "unit": None}
step = [sc.Step("dispatch", "heat5")]
for label, prio, new_prio, cut in (("federal takeover", sc.P_CRITICAL, sc.P_BULLHORN, False),
                                   ("federal takeover", sc.P_CRITICAL, sc.P_CROSS, False),
                                   ("state units", sc.P_CRITICAL, sc.P_BULLHORN, False),
                                   ("heat 4", sc.P_IMPORTANT, sc.P_CRITICAL, True),       # the takeover still cuts the level 4 report
                                   ("losing update", sc.P_AMBIENT, sc.P_BULLHORN, True)):  # and a bullhorn line cuts routine talk
    c.queue, c.current = [], cur(label, prio)
    c.enqueue(step, new_prio, 20, "new line")
    assert c.current["yield"] == cut, (label, new_prio, c.current["yield"])
print("OK")
