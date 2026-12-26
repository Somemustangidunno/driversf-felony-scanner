"""The said log: a row per clip played (with its transcript from the lines index), a file per game session, an empty session's
file removed. Run: python tests/test_said_log.py"""
import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import scanner as sc

tmp = Path(tempfile.mkdtemp())
index = tmp / "lines_index.jsonl"
index.write_text(json.dumps({"f": "cop1/acknowledgegeneral/temp.mp3", "t": "Copy."}) + "\n", encoding="utf-8")
log = sc.SaidLog(tmp / "logs", index)
first = log.path
log.said(4, "unit on scene", "onscene", "cop1", Path("C:/chatter/cop1/acknowledgegeneral/temp.mp3"), cut=False)
log.said(4, "unit on scene", "onscene", "cop1", Path("C:/chatter/cop1/other/x.mp3"), cut=True)
rows = [line.split("\t") for line in first.read_text(encoding="utf-8").splitlines()]
assert rows[0] == list(sc.SaidLog.COLUMNS), rows[0]
assert rows[1][1:] == ["4", "unit on scene", "onscene", "cop1", "cop1/acknowledgegeneral/temp.mp3", "Copy.", ""], rows[1]
assert rows[2][6:] == ["", "cut"], rows[2]  # no transcript in the index; cut short
time.sleep(1.1)  # (the file names are by the second)
log.new_session()
assert first.exists() and log.path != first  # the session with lines is kept, the next one has its own file
empty = log.path
time.sleep(1.1)
log.new_session()
assert not empty.exists() and log.path.exists()  # a session where nothing was said leaves no file
print("ok")
