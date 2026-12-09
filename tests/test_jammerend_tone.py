"""Dispatch's "comms are back" line comes with the emergency tone. Run: python tests/test_jammerend_tone.py"""
import sys, json, threading
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import scanner as sc

cfg = json.loads((Path(__file__).resolve().parent.parent / "config.json").read_text())
lib = sc.Library(cfg["chatter_root"])
c = sc.Chatter(cfg, lib, mock.MagicMock(), mock.MagicMock())
clips, voice = c._clips(sc.Step("dispatch", "dispatchjammerend"), set())
names = ["/".join(p.parts[-3:]) if not isinstance(p, tuple) else "static" for p in clips]
assert any("misc/emergency" in n for n in names), names
assert any("dispatchjammerend" in n for n in names), names
print("OK", names)
