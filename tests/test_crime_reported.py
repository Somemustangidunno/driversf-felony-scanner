"""A crime report on the player: dispatch calls out the crime that was reported, before the routine talk (no audio needed)."""
import sys, unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import scanner  # noqa: E402


class CrimeReported(unittest.TestCase):
    def ask(self, line, in_pursuit=False):
        for rx, event in scanner.EVENTS if hasattr(scanner, "EVENTS") else scanner.PATTERNS:
            if m := rx.search(line):
                break
        self.assertEqual(event, "crime_reported")
        said = []
        me = SimpleNamespace(in_pursuit=in_pursuit, next_idle=0.0, REPORT_CALLS=scanner.Director.REPORT_CALLS,
                             chatter=SimpleNamespace(enqueue=lambda steps, **k: said.append((steps, k))))
        scanner.Director.on_crime_reported(me, *m.groups())
        return said, me

    def test_the_call_fits_the_crime(self):
        for reason, action in (("HIT AND RUN", "dispatchcallhitandrun"), ("SPEEDING", "dispatchcallspeeding"), ("DANGEROUS DRIVING", "dispatchcallspeeding"), ("nil", "dispatchcallspeeding")):
            said, me = self.ask(f"[Lua] [Scanner] crime reported level=3 reason={reason}")
            self.assertEqual(said[0][0][0].action, action)
            self.assertEqual(said[0][1]["prio"], scanner.P_IMPORTANT)
            self.assertGreater(me.next_idle, 0)

    def test_not_in_a_pursuit(self):
        self.assertEqual(self.ask("[Scanner] crime reported level=2 reason=SPEEDING", in_pursuit=True)[0], [])


if __name__ == "__main__":
    unittest.main()
