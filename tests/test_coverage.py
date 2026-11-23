"""Every action the scanner asks for must have a recording for at least one voice that may say it (needs the audio)."""
import json, sys, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import scanner  # noqa: E402

CFG = ROOT / "config.json"
# actions only some roles say: (action -> profile prefixes allowed to say it)
ROLE = {"heat5": ("fed",), "dispatchcallspeeding": ("dispatch",), "dispbreakaway": ("dispatch",), "requestsitrep": ("dispatch",), "backupontheway": ("dispatch",)}


@unittest.skipUnless(CFG.exists(), "no config.json")
class Coverage(unittest.TestCase):
    def test_every_action_has_a_voice(self):
        lib = scanner.Library(json.loads(CFG.read_text())["chatter_root"])
        profiles = [p.name for p in lib.root.iterdir() if p.is_dir()]
        missing = [a for a in scanner.ACTIONS if not any(lib.has(p, a) for p in profiles if p != "misc")]
        self.assertEqual(missing, [])

    def test_unit_lines_have_wide_voices(self):
        lib = scanner.Library(json.loads(CFG.read_text())["chatter_root"])
        cops = lib.profiles("cop")
        for a in scanner.CORE:
            self.assertTrue(sum(lib.has(c, a) for c in cops) >= 3, a)


if __name__ == "__main__":
    unittest.main()
