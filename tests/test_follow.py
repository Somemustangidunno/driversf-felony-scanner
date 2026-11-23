"""follow(): lines are read once, whole and in order, a CRLF split between its two characters is not a shrinking log,
and a log that really shrinks is read again from the start. Run: python tests/test_follow.py"""
import sys, importlib.util, os, tempfile
from pathlib import Path
spec=importlib.util.spec_from_file_location('sc',str(Path(__file__).resolve().parent.parent/'scanner.py')); sc=importlib.util.module_from_spec(spec); spec.loader.exec_module(sc)
sc.SPEED=50.0   # the idle naps are short
logged=[]
sc.say_log=lambda *a: logged.append(' '.join(str(x) for x in a))
p=str(Path(tempfile.mkdtemp())/'follow_test.log')
open(p,'wb').write(b'old session line 1\r\nold session line 2\r\n')   # what is there when the scanner starts
g=sc.follow(Path(p))
def drain():
    out=[]
    while True:
        v=next(g)
        if v is None: return out
        out.append(v)
assert drain()==[], 'the existing lines must not be replayed'
def append(b):
    with open(p,'ab') as f: f.write(b)
got=[]
# chunks cut at awkward places: right after \r, in the middle of a line, a line split over three writes
append(b'new 1\r'); got+=drain()
append(b'\nnew 2\r\nnew '); got+=drain()
append(b'3 partly'); got+=drain()
append(b' done\r\n[Lua] [Scanner] state heat=1 speed=3'); got+=drain()
append(b'0.5 damage=0.00\r\nlast\r\n'); got+=drain()
want=['new 1','new 2','new 3 partly done','[Lua] [Scanner] state heat=1 speed=30.5 damage=0.00','last']
print('lines   :',got)
assert got==want, 'every line exactly once, whole, in order'
assert not any('shrank' in l for l in logged), 'no false reopen'
# a real truncation: a new game rewrites the file shorter
open(p,'wb').write(b'fresh game 1\r\nfresh game 2\r\n')
got2=drain()
print('rewrite :',got2,'| log:',logged)
assert got2==['fresh game 1','fresh game 2'] and any('shrank' in l for l in logged)
print('OK')
