#!/usr/bin/env python3
"""driversf-felony-scanner: police-scanner chatter and pursuit music for Driver San Francisco.

It follows Driver.log (the mod's Lua scripts and the game's own scripts print what happens), turns lines into
events, and plays radio chatter (Unit Vehicles' recorded lines) and pursuit music over the game's sound.

    python scanner.py                       # follow the live log
    python scanner.py --dry-run --replay LOG --speed 20     # no sound: print what would play for a recorded log

Chatter follows the Unit Vehicles addon's radio (one transmission at a time, a key-up chirp and a key-off around each, static
or an emergency tone before some lines, follow-up chains) with these differences: a unit keeps its voice for the whole pursuit
and another voice says a line its own does not have, a chain is dropped when its first line has no recording (no reply to
nothing), a reply is only ever the answer to a line that was spoken, the important lines (a unit down, a hit, a level change,
the federal takeover, a roadblock, the end of a pursuit) go first and cut a routine line short, lines too old to matter are
dropped, no line repeats until a good number of others have played, and a pursuit that ends cancels what was queued for it.
"""

from __future__ import annotations

import argparse
import atexit
import collections
import json
import os
import random
import re
import struct
import subprocess
import sys
import threading
import traceback
import time
from pathlib import Path

AUDIO = (".mp3", ".wav")
SPEED = 1.0  # --speed: replay clock factor (dry runs)
DRY = False

# priorities: a higher one goes first and, from two above, cuts a transmission that is already playing
P_IDLE, P_AMBIENT, P_EVENT, P_IMPORTANT, P_HIT, P_CRITICAL, P_BULLHORN, P_CROSS = 1, 2, 3, 4, 5, 6, 6.5, 7  # a unit hit cuts into the talk below it, a bullhorn warning goes before a hit, a unit down (critical) into a hit
# How long a line stays worth saying (s): a line that has waited longer for its turn is dropped, because what it is about has passed
# (a hit is old news in 3 s, a unit down or a level change is not). Each say() names its own; these are the ones it does not.
# Urgent talk (a wreck, a hit, a level, a roadblock about to be hit) is old news in seconds; what is not urgent can wait its turn.
LINE_AGE = {"joined": 25, "damaged": 20, "dismiss": 30, "stopped": 10, "regained": 20, "losing": 20, "losingupdate": 30}
DEFAULT_AGE = 10.0
AMBIENT_AGE = 30.0  # the random pursuit talk
STALE_EXTRA = 8.0  # s: the later steps of a sequence are dropped when it began longer ago than its age plus this (the moment has passed)

# Every action folder the scanner can ask for (tools/index_lines.py indexes these; tests/test_coverage.py checks each has a voice).
ACTIONS = (
    "acknowledgegeneral addressgroup aggressive arrest arrestacknowledge backupontheway busting callresponding closetoenemy "
    "d_location damaged damagedcheckin dispatchacknowledgerequest dispatchcalldamagetoproperty dispatchcallhitandrun "
    "dispatchcallspeeding dispatchcallstreetracing dispatchidletalk dispatchmultipleunitsdownacknowledge dispbreakaway "
    "donotdisengage enemycrashed foundenemy heat2 heat3 heat4 heat5 heat5acknowledge heat5argue heat5reassure heat6 hittraffic "
    "identify idletalk losing losingupdate lost lostacknowledge multipleunitsdown onscene passive pursuitstartacknowledge "
    "pursuitstartranaway pursuitstartwanted fine bullhorn/arrest bullhorn/closetoenemy bustevaded callrequestdescription dispatchcallunknowndescription pursuitstartacknowledgehigh pursuitstartacknowledgemed backuponscene denyrequest denybackupacknowledge stuntjump stuntroll stuntspin dispatchjammerend denybackup quadrant rammed rammedenemy requestbackup requestdisengage requestsitrep responding "
    "ptspikestriphit ptempmissed rhinohit roadblockdeployed roadblockhit roadblockmissed sitrep trafficstoprammed trafficstopspeeding unitrequest wreck"
).split()

# Lines that lead into a place name get a random one from dispatch/d_location after them (there is no way to name the real
# place): action -> (folders played before the line, folders played after it), as Unit Vehicles builds its calls
# (address group, the call, a location, the unit request) and its breakaway report (the report, a location, a quadrant).
CALL = (("addressgroup",), ("d_location", "unitrequest"))
AROUND = {
    "dispatchcallspeeding": CALL,
    "dispatchcallhitandrun": CALL,
    "dispatchcallstreetracing": CALL,
    "dispatchcalldamagetoproperty": CALL,
    "dispbreakaway": ((), ("d_location", "quadrant")),
}

DEFAULTS = {
    "chatter": True,
    "music": True,
    "chatter_volume": 0.9,
    "music_volume": 0.7,
    "duck_volume": 0.3,
    "duck_game": False,  # the game's own sound (Driver.exe in the Windows mixer) dips while a line is spoken (the start window asks)
    "duck_game_volume": 0.6,  # its level then, a share of what it was
    "heat_songs_by_level": False,  # Most Wanted's heat songs (t1heat2a ...): True = the song's number is the felony level, False = any of them
    "theme": "random",
    "theme_blacklist": [],
    "garage_patterns": [],
    "idle_chatter_seconds": [45, 120],
    "dispatch_idle_seconds": [120, 180],
    "pursuit_chatter_seconds": [4, 8],
    "ambient_cooldown_scale": 0.6,
    "after_pursuit_quiet_seconds": 30,
    # lines whose transcript (tools/index_lines.py) matches one of these regular expressions are never played: the game has
    # one suspect (spike strips: tagged "spikes", said when the roadblock has a strip; talk of the helicopter is not blocked: tools/tag_lines.py tags it "air", and only the helicopter's own situations ask for it)
    # (lines_skip.txt has the names of those files, for a player without transcripts)
    "line_blacklist": [
        r"\bmultiple (suspect |target )?(vehicles|suspects|targets)\b", r"\bboth (vehicles|suspects)\b",
    ],
    "lines_index": "lines_index.jsonl",
}


def now() -> float:
    return time.monotonic() * SPEED


def nap(seconds: float) -> None:
    time.sleep(max(seconds, 0.0) / SPEED)


LOG_FILE = Path(__file__).with_name("scanner.log")  # what it did, for finding out why a line played


def say_log(*args) -> None:
    text = " ".join(str(a) for a in args)
    print(time.strftime("%H:%M:%S"), text, flush=True)
    if not DRY:
        try:
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(time.strftime("%H:%M:%S ") + text + chr(10))
        except OSError:
            pass


# --- events from the log -------------------------------------------------------------------------------------------

PATTERNS = [
    (re.compile(r"GAMESTATE>Game Started"), "session_start"),
    (re.compile(r"\[Scanner\] alive"), "alive"),
    (re.compile(r"\[Scanner\] state rule raises"), "state_rule"),
    (re.compile(r"\[Scanner\] panels id=(\S+) model=(\d+) (?:who=(\w) )?damage=([\d.]+) pv=(\S+) sv=(\S+) w=(\S+)"), "panels"),
    (re.compile(r"\[Scanner\] panelrec model=(\d+) (\S+)"), "panelrec"),
    (re.compile(r"\[Scanner\] cop start"), "cop_start"),
    (re.compile(r"\[Scanner\] cop end how=(\w+)"), "cop_end"),
    (re.compile(r"\[Scanner\] cross model=(\d+)"), "cross_armed"),
    (re.compile(r"\[Scanner\] cross here(?: id=(\S+))?"), "cross_here"),
    (re.compile(r"\[Scanner\] cross gone"), "cross_gone"),
    (re.compile(r"\[Scanner\] garage in"), "garage_in"),
    (re.compile(r"\[Scanner\] garage out"), "garage_out"),
    (re.compile(r"Presence set to Trying To Lose The Cops"), "pursuit_start"),
    (re.compile(r"GETAWAY CONSIDERED RESISTING ARREST"), "resisting"),
    (re.compile(r"CHASER WARNING\s*$"), "chaser_warning"),
    (re.compile(r"getawaysettings changed to Heat(\d)"), "heat"),
    (re.compile(r"\[Scanner\] car joined id=(\S+) model=(\d+)"), "car_joined"),
    (re.compile(r"(?:(\S+) )?MODEL ID: (\d+) TAKING DOWN"), "takedown"),
    (re.compile(r"(?:(\S+) )?MODEL ID: (\d+) DAMAGE LEVEL: ([\d.]+) FOLLOWING AT LOW HP"), "low_hp"),
    (re.compile(r"\[Scanner\] cop_wrecked model=(\d+)(?: id=(\S+))?"), "cop_wrecked"),
    (re.compile(r"Cop dismissed: model (\d+)(?: id=(\S+))?"), "dismissed"),
    (re.compile(r"\[Scanner\] roadblock car id=(\S+) model=(\d+)"), "roadblock_car"),
    (re.compile(r"\[Scanner\] roadblock outlook (approved|denied)"), "roadblock_outlook"),
    (re.compile(r"\[Scanner\] spikes planned"), "spikes_planned"),
    (re.compile(r"\[Scanner\] spikes laid side=(left|middle)"), "spikes_laid"),
    (re.compile(r"\[Scanner\] spikes hit"), "spikes_hit"),
    (re.compile(r"\[Scanner\] spikes missed"), "spikes_missed"),
    (re.compile(r"\[Scanner\] emp (hit|missed) id=(\S+) model=(\d+)"), "emp"),
    (re.compile(r"TRIED TO SPAWN ROADBLOCK"), "roadblock_try"),
    (re.compile(r"TRIED SPAWNING BOTH RIGHT CARS"), "roadblock_layout"),
    (re.compile(r"TRIED SPAWNING ALL CARS"), "roadblock_layout_all"),
    (re.compile(r"NO ROADBLOCK"), "roadblock_none"),
    (re.compile(r"\[Scanner\] roadblock_passed"), "roadblock_passed"),
    (re.compile(r"FELONY ROADBLOCK SPAWNED"), "roadblock"),
    (re.compile(r"\[Scanner\] state (.*)$"), "state"),
    (re.compile(r"\[Scanner\] collision (.*)$"), "collision"),
    (re.compile(r"\[Scanner\] unit (.*)$"), "unit"),
    (re.compile(r"\[Scanner\] stunt (.*)$"), "stunt"),
    (re.compile(r"\[Scanner\] escaping started"), "escaping_started"),
    (re.compile(r"\[Scanner\] escaping stopped"), "escaping_stopped"),
    (re.compile(r"HEAT TABLE SEARCHING SET TO TRUE"), "escaping_started"),
    (re.compile(r"HEAT TABLE SEARCHING SET TO FALSE"), "escaping_stopped"),
    (re.compile(r"\[Scanner\] busting started"), "busting_started"),
    (re.compile(r"\[Scanner\] busting stopped"), "busting_stopped"),
    (re.compile(r"\[Scanner\] cutscene on"), "cutscene_on"),
    (re.compile(r"\[Scanner\] cutscene off"), "cutscene_off"),
    (re.compile(r"\[Scanner\] fine paid"), "fine_paid"),
    (re.compile(r"SHOULD START GETAWAY FROM (?:SPOTTING REPORTED VEHICLE|REPORTED OFFENDER CAUSING CRIMES)"), "reported_spot"),
    (re.compile(r"\[Scanner\] crime reported level=(\d+) reason=(.*?)\s*$"), "crime_reported"),
    (re.compile(r"\[Scanner\] repair needed"), "repair_needed"),
    (re.compile(r"\[Scanner\] repaired"), "repaired"),
    (re.compile(r"\[Scanner\] repair cancelled"), "repair_cancelled"),
    (re.compile(r"\[Scanner\] repair ended"), "repair_ended"),
    (re.compile(r"SHOW ESCAPED PROMPT"), "escaped"),
    (re.compile(r"SAVE GAME called at: .*got busted"), "busted"),
    (re.compile(r"SAVE GAME called at: .*got wrecked"), "player_wrecked"),
    (re.compile(r"Pursuit census \(over\)"), "pursuit_over"),
]


def fields(text: str) -> dict[str, str]:
    """The key=value pairs of a [Scanner] line."""
    return dict(re.findall(r"(\w+)=(\S+)", text))


def parse(line: str, garage: list) -> tuple[str, tuple] | None:
    for rx, name in PATTERNS:
        m = rx.search(line)
        if m:
            if name in ("state", "collision", "unit", "stunt"):
                return name, (fields(m.group(1)),)
            return name, m.groups()
    for rx in garage:
        if rx.search(line):
            return "garage_enter", ()
    return None


# --- the chatter library -----------------------------------------------------------------------------------------


class Library:
    """Files of chatter_root/<profile>/<action>/, listed once. A file is not picked again until every other that fits was, and the lines
    whose transcript matches the blacklist (the index of tools/index_lines.py) are never picked."""

    def __init__(self, root: str, blocked: set[str] | None = None, tags: dict[str, list[str]] | None = None):
        self.root = Path(root)
        self.blocked = blocked or set()
        self.tags = tags or {}  # profile/action/file -> what situations it fits (tools/tag_lines.py)
        self.cache: dict[str, list[Path]] = {}
        self.used: dict[Path, int] = {}  # file -> the number of the pick it was last in
        self.picks = 0

    def files(self, profile: str, action: str) -> list[Path]:
        key = f"{profile}/{action}"
        if key not in self.cache:
            d = self.root / profile / action
            try:
                found = sorted(p for p in d.iterdir() if p.suffix.lower() in AUDIO)
            except OSError:
                found = []
            self.cache[key] = [p for p in found if f"{key}/{p.name}" not in self.blocked] or ([] if not found else found[:0])
        return self.cache[key]

    def has(self, profile: str, action: str) -> bool:
        return bool(self.files(profile, action))

    def pick(self, profile: str, action: str, want: tuple = ()) -> Path | None:
        required = {w[1:] for w in want if w.startswith("=")}  # "=air": only a line with that tag will do (else this voice has none); with several, a line with all of them
        want = tuple(w.lstrip("=") for w in want)
        """A clip of a folder. A line the index tagged (RESTRICTED: it names spikes, an opening on one side ...) is played only
        when `want` holds its tag; with tags in `want`, the lines that have one are the ones chosen when there are any."""
        files = self.files(profile, action)
        if self.tags:
            def tagged(f):
                return [t for t in self.tags.get(f"{profile}/{action}/{f.name}", ()) if not (action == "stuntspin" and t == "brake")]  # (a spin line about the brakes is a spin line too)
            files = [f for f in files if not tagged(f) or set(tagged(f)) <= set(want)]
            hit = [f for f in files if tagged(f) and set(tagged(f)) & set(want)]
            files = hit or files
            if required:
                files = [f for f in files if required <= set(self.tags.get(f"{profile}/{action}/{f.name}", ()))]  # (all of them: "=loose" and "=bumper" is a line about a loose bumper)
        elif required:
            return None
        if not files:
            return None
        never = [f for f in files if f not in self.used]
        # all heard before: one of the longest ago (a few to choose from, so the order of a folder is not learned)
        f = random.choice(never or sorted(files, key=self.used.get)[: max(1, len(files) // 4)])
        self.picks += 1
        self.used[f] = self.picks
        return f

    def profiles(self, prefix: str) -> list[str]:
        try:
            return sorted(p.name for p in self.root.iterdir() if p.is_dir() and re.fullmatch(prefix + r"\d+", p.name))
        except OSError:
            return []


# A tagged line (tools/tag_lines.py: names spikes, an opening on one side, a lost bumper, a rail ...) fits only the situations
# that ask for its tag; an untagged line fits any.


def load_tags(cfg: dict, base: Path) -> dict[str, list[str]]:
    path = base / "lines_tags.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def load_blocked(cfg: dict, base: Path) -> set[str]:
    """Keys (profile/action/file) of the lines lines_skip.txt names, and of the indexed ones whose transcript matches the blacklist."""
    try:
        listed = Path(__file__).with_name("lines_skip.txt").read_text(encoding="utf-8").splitlines()
    except OSError:
        listed = []
    blocked = {line.strip() for line in listed if line.strip() and line[0] != "#"}
    path = base / cfg.get("lines_index", "lines_index.jsonl")
    if not path.exists() or not cfg.get("line_blacklist"):
        return blocked
    rx = re.compile("|".join(f"(?:{p})" for p in cfg["line_blacklist"]), re.I)
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if rx.search(row.get("t", "")):
            blocked.add(row["f"])
    return blocked


class SaidLog:
    """What the radio said, for comparing with the full transcript later: one tab-separated file per game session (logs/said-<start>.tsv:
    a new one at each "Game Started", and one when the scanner starts),
    a row per clip played: date and time, felony level, the sequence's label, its step, the voice, the clip (profile/action/file,
    as lines_index.jsonl names it), its transcript (empty when the index has none) and whether it was cut short."""

    COLUMNS = ("time", "heat", "sequence", "step", "voice", "clip", "transcript", "cut")

    def __init__(self, folder: Path, index: Path | None):
        self.text: dict[str, str] = {}
        if index is not None and index.exists():
            for line in index.read_text(encoding="utf-8").splitlines():
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                self.text[row.get("f", "")] = row.get("t", "")
        self.folder, self.lock, self.rows = folder, threading.Lock(), 0
        self.new_session()

    def new_session(self) -> None:
        """A file of its own for this game session (the one before, if nothing was said in it, goes)."""
        old = getattr(self, "path", None)
        if old is not None and self.rows == 0:
            old.unlink(missing_ok=True)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.path, self.rows = self.folder / time.strftime("said-%Y%m%d-%H%M%S.tsv"), 0
        self._write(self.COLUMNS)

    def _write(self, cells) -> None:
        clean = [str(c).replace("\t", " ").replace("\n", " ") for c in cells]
        try:
            with self.lock, open(self.path, "a", encoding="utf-8") as f:
                f.write("\t".join(clean) + "\n")
        except OSError:
            pass

    def said(self, heat, sequence: str, step: str, voice: str, clip: Path, cut: bool) -> None:
        key = "/".join(clip.parts[-3:])
        self.rows += 1
        self._write((time.strftime("%Y-%m-%d %H:%M:%S"), heat, sequence, step, voice or "", key, self.text.get(key, ""), "cut" if cut else ""))


# --- audio ----------------------------------------------------------------------------------------------------------

MIXER = (44100, -16, 2, 1024)  # frequency, 16-bit signed, stereo, buffer frames (23 ms)


class Audio:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        if not DRY:
            import pygame

            self.pg = pygame
            pygame.mixer.pre_init(*MIXER)
            pygame.mixer.init()
            pygame.mixer.set_num_channels(6)
            self.voice = pygame.mixer.Channel(0)
            self.fx = pygame.mixer.Channel(3)  # radio static under a line (music uses 1 and 2)
        self.chatter_busy = False

    def warm(self, paths) -> None:
        """Read the clips of a transmission into the system's file cache while the first one is being said (on a hard disk a first
        read takes 15 to 50 ms a file, which would be a pause before each clip): the clips are then loaded from memory."""
        paths = [p for p in paths if isinstance(p, Path)]
        if DRY or not paths:
            return

        def read():
            for p in paths:
                try:
                    p.read_bytes()
                except OSError:
                    pass

        threading.Thread(target=read, daemon=True).start()

    def play_fx(self, path: Path) -> None:
        """Start a clip on the effects channel and go on (the static that plays under a line)."""
        say_log("   >> (under)", "/".join(path.parts[-3:]))
        if DRY:
            return
        try:
            snd = self.pg.mixer.Sound(str(path))
        except Exception:
            return
        snd.set_volume(self.cfg["chatter_volume"] * 0.7)
        self.fx.play(snd)

    def play_voice(self, path: Path, abort=None, limit: float = 0.0) -> bool:
        """Play one chatter clip (its first `limit` seconds, 0 = all of it) and wait for it to finish; False when `abort()` cut it short."""
        say_log("   >>", "/".join(path.parts[-3:]))
        if DRY:
            end = now() + (limit or 1.6)
            while now() < end:
                if abort and abort():
                    return False
                nap(0.05)
            return True
        try:
            snd = self.pg.mixer.Sound(str(path))
        except Exception as e:  # unreadable file: skip it
            say_log("cannot play", path, e)
            return True
        snd.set_volume(self.cfg["chatter_volume"])
        self.voice.play(snd, maxtime=int(limit * 1000))
        while self.voice.get_busy():
            if abort and abort():
                self.voice.stop()
                return False
            time.sleep(0.02)
        return True

    def stop_voice(self) -> None:
        if not DRY:
            self.voice.stop()


# --- music ----------------------------------------------------------------------------------------------------------


def _decoder_init() -> None:
    """The song decoder process: pygame's mixer in the scanner's format, on no sound device."""
    os.environ["SDL_AUDIODRIVER"] = "dummy"
    import pygame

    pygame.mixer.pre_init(*MIXER)
    pygame.mixer.init()


def _decode(path: str) -> bytes:
    """A song's samples, decoded in the decoder process."""
    import pygame

    return pygame.mixer.Sound(path).get_raw()



class GameDuck:
    """The game's sound dips under the radio, as the engine and effects do in the Need for Speed games: Driver.exe's audio
    session (the Windows mixer's per-app volume, through pycaw) fades to `level` of its volume while `wanted()` is true and back
    when it ends. Its own thread (COM is set up per thread). The volume is put back only if it is still the one this set (a change
    in the mixer meanwhile is the player's); the volume it had is kept in game_duck.json until it is back, because Windows
    remembers an app's volume across runs: a scanner closed mid-line puts it back at its next start."""

    DOWN, UP, HOLD = 0.25, 0.8, 1.5  # s: the fade down, the fade back, and how long after a line it waits (the gap to the reply: 0.5-1.4)
    STATE = Path(__file__).with_name("game_duck.json")

    def __init__(self, level: float, wanted, process: str = "Driver.exe"):
        self.level, self.wanted, self.process = max(0.0, min(1.0, level)), wanted, process.lower()
        self.original: dict[int, float] = {}  # process id -> its volume before the dip
        self.set_to: dict[int, float] = {}  # process id -> the volume this last set
        self.stop = False

    @staticmethod
    def available() -> bool:
        try:
            import pycaw.pycaw  # noqa: F401
        except Exception:  # noqa: BLE001 (not installed, or not Windows)
            return False
        return True

    def _sessions(self) -> dict:
        from pycaw.pycaw import AudioUtilities

        out = {}
        for s in AudioUtilities.GetAllSessions():
            p = s.Process
            if p is not None and p.name().lower() == self.process:
                out[p.pid] = s.SimpleAudioVolume
        return out

    def _save(self) -> None:
        try:
            if self.original:
                self.STATE.write_text(json.dumps({str(k): v for k, v in self.original.items()}), encoding="utf-8")
            else:
                self.STATE.unlink(missing_ok=True)
        except OSError:
            pass

    def _restore_left_over(self) -> None:
        """A dip an earlier run left (closed mid-line): the game's volume back to what it was."""
        try:
            left = json.loads(self.STATE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for pid, vol in self._sessions().items():
            if str(pid) in left:
                vol.SetMasterVolume(float(left[str(pid)]), None)
                say_log(f"game sound: back to {float(left[str(pid)]):.2f} (left dipped by the last run)")
        self.STATE.unlink(missing_ok=True)

    def _apply(self, share: float) -> None:
        """Every session of the game at `share` (0..1) of the way from its own volume down to the dip (0: its own)."""
        for pid, vol in self._sessions().items():
            if pid not in self.original:
                if share <= 0:
                    continue
                self.original[pid] = vol.GetMasterVolume()
                self._save()
            elif pid in self.set_to and abs(vol.GetMasterVolume() - self.set_to[pid]) > 0.02:
                self.original.pop(pid)  # changed in the mixer meanwhile: the player's level, left alone
                self.set_to.pop(pid, None)
                self._save()
                continue
            target = self.original[pid] * (1.0 - share * (1.0 - self.level))
            vol.SetMasterVolume(target, None)
            self.set_to[pid] = target
            if share <= 0:
                self.original.pop(pid)
                self.set_to.pop(pid, None)
                self._save()

    def run(self) -> None:
        import comtypes

        comtypes.CoInitialize()
        try:
            self._restore_left_over()
        except Exception as error:  # noqa: BLE001
            say_log("game sound: could not check the last run's dip:", error)
        share, last_wanted, step = 0.0, -1e9, 0.05
        while not self.stop:
            t = time.monotonic()
            if self.wanted():
                last_wanted = t
            goal = 1.0 if t - last_wanted < self.HOLD else 0.0
            if goal != share:
                rate = step / (self.DOWN if goal > share else self.UP)
                share = min(goal, share + rate) if goal > share else max(goal, share - rate)
                try:
                    self._apply(share)
                except Exception as error:  # noqa: BLE001 (the game closed, the device changed): tried again on the next step
                    say_log("game sound:", error)
            time.sleep(step)
        try:
            self._apply(0.0)
        except Exception:  # noqa: BLE001
            pass

    def start(self) -> None:
        self.thread = threading.Thread(target=self.run, daemon=True, name="game-duck")
        self.thread.start()

    def close(self) -> None:
        """Back to full on exit (the thread puts it back as it ends; the state file covers a scanner that is killed)."""
        self.stop = True
        if getattr(self, "thread", None) is not None:
            self.thread.join(2.0)


class Music:
    """The pursuit music of a Unit Vehicles theme folder: intro, heat, transition, cooldown (high / low), busted, escaped.

    intro -> heat (shuffled songs, one after another); a level change plays a transition then goes on with heat; cooldown
    high while the cops are losing you; cooldown low after the pursuit until it ends; busted and escaped play once. The
    volume drops while a chatter line plays.

    The songs are short, so they are decoded into memory and played on a channel of their own: the next song is queued on the
    channel before the current one ends, which starts it the moment it ends (no pause), and a new state starts at once on the
    other channel while the old song fades out in 0.12 s."""

    # state -> the folders under the theme: <category>[/<heat tier>]/[high|low]. A theme either has one set of songs per category
    # ("heat/default", "cooldown/default/high") or one per heat tier ("heat/1" ... "heat/4": Need for Speed Most Wanted's themes), and
    # then the tier is the felony level, or the nearest tier the theme has. "busting" (the song while the arrest countdown runs) is
    # optional: a theme without it keeps playing what it was.
    FOLDERS = {
        "intro": ("intro",),
        "heat": ("heat",),
        "transition": ("transition",),
        "cooldown_high": ("cooldown", "high"),
        "cooldown_low": ("cooldown", "low"),
        "busted": ("busted",),
        "escaped": ("escaped",),
        "busting": ("busting",),
    }
    LOOPING = ("heat", "cooldown_high")
    JOINED = ("intro", "transition")  # played as one sound with the pursuit song that follows them (_start)
    NEXT = {"intro": "heat", "transition": "heat", "cooldown_low": "idle", "busted": "idle", "escaped": "idle"}

    def __init__(self, cfg: dict, audio: Audio):
        self.cfg, self.audio = cfg, audio
        found = find_themes(cfg)
        self.theme_dirs = {name: path for name, (path, _) in found.items()}
        self.theme_sets = {name: s for name, (_, s) in found.items()}
        self.after_busting: str | None = None  # the state that follows the busting song once it has played out (busted)
        self._rearm = False
        chosen = cfg.get("music_set")  # the game the player chose at the start (ask_music_set)
        self.themes = sorted(n for n, (_, s) in found.items() if not chosen or s == chosen) if cfg.get("music", True) else []  # (no music: none)
        self.heat = 1  # the felony level: which heat tier of a theme that has them, which of its heat songs
        self.theme: str | None = None
        self.state = "idle"
        self.pending: str | None = None
        self.recent: collections.deque = collections.deque(maxlen=6)
        self.duck = False
        self.level = 1.0
        self.lock = threading.Lock()
        self.current_end = 0.0  # dry run: when the fake song ends
        self.sounds: collections.OrderedDict = collections.OrderedDict()
        self.channels = [audio.pg.mixer.Channel(1), audio.pg.mixer.Channel(2)] if not DRY else []
        self.chan = 0  # the channel the music plays on
        self.loop_low = False  # the low cooldown song loops (the car still has to be repaired)
        self.silence = None if DRY else audio.pg.mixer.Sound(buffer=bytes(4096))  # replaces a retired channel's queued song
        self.retired = [0.0, 0.0]  # per channel: when a fade-out is over (anything still sounding then is stopped)
        self.playing: tuple[str, Path] | None = None  # (state, song) now playing
        self.queued: tuple[str, Path, object] | None = None  # (state, song, Sound) queued on the channel
        self.sent_volume = -1.0
        self.decoder = None  # the song decoder process (_decoder_pool)
        self.decoder_lock = threading.Lock()
        self.joined: tuple[float, str, Path] | None = None  # (when, state, song): the song joined behind an intro, playing from then (_start)

    def choose_theme(self) -> None:
        want = self.cfg.get("theme", "random")
        self.theme = want if want in self.themes else (random.choice(self.themes) if self.themes else None)
        say_log("music theme:", self.theme)

    def escaped_is_cooldown(self) -> bool:
        """NFS Heat's themes: no cooldown folder, and their "escaped" songs are the cooldown (cooldown1a ... per heat level), which
        Heat plays while the cops are losing you; the escape itself is quiet."""
        if not self.theme:
            return False
        root = self.theme_dirs[self.theme]
        if (root / "cooldown").is_dir():
            return False
        return any(p.stem.lower().startswith("cooldown") for p in (root / "escaped").rglob("*") if p.suffix.lower() in AUDIO)

    def songs(self, state: str) -> list[Path]:
        if not self.theme:
            return []
        category, *rest = self.FOLDERS[state]
        if self.escaped_is_cooldown():
            if state == "cooldown_high":
                category, rest = "escaped", []
            elif state in ("escaped", "cooldown_low"):
                return []
        base = self.theme_dirs[self.theme] / category
        try:
            tiers = sorted((int(p.name), p) for p in base.iterdir() if p.is_dir() and p.name.isdigit())
        except OSError:
            return []
        want = max(1, self.heat)
        # "default" first, then the tiers: the felony level's own, else the nearest (the lower one first)
        folders = [base / "default"] + [p for _, p in sorted(tiers, key=lambda tp: (abs(tp[0] - want), tp[0]))]
        for folder in folders:
            try:
                found = sorted(p for p in folder.joinpath(*rest).iterdir() if p.suffix.lower() in AUDIO)
            except OSError:
                continue
            if found:
                return self._by_level(state, found)
        return []

    HEAT_NUMBER = re.compile(r"heat(\d)[a-z]?$")

    INTENSITY = re.compile(r"intensity_0*(\d)")

    def _by_level(self, state: str, songs: list[Path]) -> list[Path]:
        if state == "heat":
            intensity = {}
            for song in songs:
                m = self.INTENSITY.search(song.stem.lower())
                if m:
                    intensity.setdefault(int(m.group(1)), []).append(song)
            if intensity:
                # NFS Rivals: intensity 1 for felony levels 1 and 2, 2 for 3 and 4, 3 for 5 and 6 (the nearest the theme has)
                want = (max(1, self.heat) + 1) // 2
                return intensity[min(intensity, key=lambda n: (abs(n - want), n))]
        return self._by_heat_number(state, songs)

    def _by_heat_number(self, state: str, songs: list[Path]) -> list[Path]:
        """With "heat_songs_by_level" (off by default: every heat song plays at random) the heat songs of Most Wanted's themes, which carry
        the felony level in their names (t1heat2a: heat 1 to 2, t1heat3b: heat 3 ...): only the songs of the current level play, the nearest number below it (above it, if there is none) when it has none. The other
        songs of a theme (intro, transition, cooldown, busted, escaped) are not by level: any of them."""
        if state != "heat" or not self.cfg.get("heat_songs_by_level", False):
            return songs
        numbered = {}
        for song in songs:
            m = self.HEAT_NUMBER.search(song.stem.lower())
            if m:
                numbered.setdefault(int(m.group(1)), []).append(song)
        if len(numbered) < 2:
            return songs
        want = max(min(numbered), self.heat)  # (heat 2's songs are for levels 1 and 2)
        below = [n for n in numbered if n <= want]
        use = max(below) if below else min(numbered)
        return numbered[use]

    def has(self, state: str) -> bool:
        return bool(self.songs(state))

    # A part the theme does not have: what plays instead (None: what is playing goes on). NFS Heat's themes have no intro (their
    # cooldown is in "escaped": escaped_is_cooldown), NFS Rivals' no transition of its own.
    MISSING = {"intro": "heat", "transition": "heat", "cooldown_high": None, "cooldown_low": None, "busting": None}

    def _real(self, state: str) -> bool:
        """Whether the theme has songs for `state` that are music: NFS Heat's transition is one silence.mp3 (a 0.24 s pause, then the
        new level's song), so it counts as none."""
        return any(not s.stem.lower().startswith("silence") for s in self.songs(state))

    def go(self, state: str) -> None:
        if state in ("escaped", "cooldown_low") and self.escaped_is_cooldown():
            # NFS Heat: the cooldown song stops when the escape is complete; an escape that waits for its repair (loop_low: the cops
            # still look out for the car) is a cooldown still: its songs go on as while they searched (cooldown_high, looping)
            state = "cooldown_high" if state == "cooldown_low" and self.loop_low else "idle"
        if state in self.MISSING and self.theme and not self._real(state):
            state = self.MISSING[state]
            if state is None:
                return
        with self.lock:
            current = self.pending or self.state
            # what already plays is not started again (a new song of the same state, the pursuit song dropped for another), and the
            # pursuit song follows an intro or a transition by itself
            if state == current and (state in self.LOOPING or state == "transition"):
                # a theme without a transition (NFS Heat, NFS Rivals): a new felony level whose songs are not the one playing (heat/3,
                # intensity_02 ...) starts one of them now, else that song played on, up to 2.5 minutes of the old level's music
                if not (state == "heat" and self.playing and self.playing[0] == "heat" and self.playing[1] not in self.songs("heat")):
                    return
            if state == "heat" and current in ("intro", "transition"):
                return
            if current == "busting" and state not in ("escaped", "idle"):
                # the busting song plays out (the countdown is shorter than it): busted follows it, nothing else cuts it
                if state == "busted":
                    self.after_busting, self._rearm = "busted", True
                return
            self.pending = state

    # -- songs in memory
    def _decoder_pool(self):
        """The song decoder process, started once (warm_decoder starts it when the scanner starts)."""
        with self.decoder_lock:
            if self.decoder is None:
                from concurrent.futures import ProcessPoolExecutor

                self.decoder = ProcessPoolExecutor(1, initializer=_decoder_init)
                atexit.register(self.decoder.shutdown, wait=False, cancel_futures=True)
            return self.decoder

    def warm_decoder(self) -> None:
        """Start the decoder process now (it takes about a second), not at the first song of a pursuit."""
        if DRY:
            return

        def warm():
            try:
                self._decoder_pool().submit(int).result(timeout=60)
            except Exception as error:  # noqa: BLE001 - _decoded decodes here then
                say_log("music: the decoder process did not start:", type(error).__name__, error)

        threading.Thread(target=warm, daemon=True).start()

    def _decoded(self, path: Path):
        """The song as a Sound, decoded in a process of its own: pygame decodes an mp3 holding the sound device, and a 2-minute NFS
        Rivals song (0.2 to 0.3 s to decode) stopped the music for that long (a gap of 0.25 s at the end of the intro, 2026-12-15;
        measured: the output stopped for 188 ms, 29 ms with the decoder process). Decoded here if the process fails."""
        pg = self.audio.pg
        try:
            return pg.mixer.Sound(buffer=self._decoder_pool().submit(_decode, str(path)).result(timeout=60))
        except Exception as error:  # noqa: BLE001 - no decoder process: the song is decoded here, as before
            say_log("music: decoder process failed, decoding here:", type(error).__name__, error)
            with self.decoder_lock:
                self.decoder = None
            return pg.mixer.Sound(str(path))

    def _sound(self, path: Path):
        snd = self.sounds.get(path)
        if snd is None:
            snd = self._trimmed(self._decoded(path))
            self.sounds[path] = snd
            while len(self.sounds) > 8:
                self.sounds.popitem(last=False)
        else:
            self.sounds.move_to_end(path)
        return snd

    SILENCE = 250  # a sample this small (of 32768) is silence
    TRIM_MAX = 88200  # frames (2 s): the most silence cut at either end (transition2 has 0.7 s of it behind: a pause before the next song)
    PAD = 16  # frames of the silence that stay

    def _trimmed(self, snd):
        """The song without the silence the mp3 decoder adds at both ends (about 50 ms in front, 10-20 ms behind: the
        encoder's delay and padding): queued back to back the songs would otherwise have a gap between them."""
        pg = self.audio.pg
        init = pg.mixer.get_init()
        if not init or init[1] != -16:
            return snd
        channels = init[2]
        raw = snd.get_raw()
        samples = memoryview(raw[: len(raw) // 2 * 2]).cast("h")
        frames = len(samples) // channels

        def loud(frame: int) -> bool:
            return any(abs(samples[frame * channels + c]) > self.SILENCE for c in range(channels))

        first = next((f for f in range(min(frames, self.TRIM_MAX)) if loud(f)), 0)
        last = next((frames - f for f in range(1, min(frames, self.TRIM_MAX)) if loud(frames - f)), frames)
        first, last = max(0, first - self.PAD), min(frames, last + self.PAD)
        if last <= first or (first == 0 and last == frames):
            return snd
        return pg.mixer.Sound(buffer=raw[first * channels * 2 : last * channels * 2])

    def _pick(self, state: str, avoid: Path | None) -> Path | None:
        songs = self.songs(state)
        fresh = [s for s in songs if s not in self.recent and s != avoid] or [s for s in songs if s != avoid] or songs
        return random.choice(fresh) if fresh else None

    # How much louder than duck_volume a music set stays while a line is spoken ("duck_volume_<set>" in the config sets its own level):
    # Most Wanted's themes are mastered about 3 dB quieter than the others; NFS Heat's louder under a line (the player's wish,
    # 2026-12-17: 0.9 x 0.55 = 0.5 of full volume, about 4 dB over the 0.315 it was).
    DUCK_EXTRA = {"mostwanted": 0.4, "rivals": 0.15, "heatday": 0.25, "heatnight": 0.25}
    # A music set's own volume when no line is spoken ("music_volume_<set>" in the config), else music_volume.
    MUSIC_VOLUME = {"heatday": 0.9, "heatnight": 0.9}

    def _duck_volume(self) -> float:
        """The music's level while a line is spoken (a share of music_volume)."""
        music_set = self.theme_sets.get(self.theme or "")
        default = self.cfg["duck_volume"] + self.DUCK_EXTRA.get(music_set, 0.0)
        return self.cfg.get(f"duck_volume_{music_set}", min(1.0, default)) if music_set else self.cfg["duck_volume"]

    def _volume(self) -> float:
        music_set = self.theme_sets.get(self.theme or "")
        volume = self.cfg.get(f"music_volume_{music_set}", self.MUSIC_VOLUME.get(music_set, self.cfg["music_volume"]))
        return volume * self.level

    # -- starting and queueing
    def _start(self, state: str) -> None:
        self.state = state
        self.queued = None
        self.joined = None
        if state != "busting":
            self.after_busting = None
        if state == "idle":
            self._stop()
            return
        song = self._pick(state, None)
        if song is None:
            say_log("music: no songs for", state)
            self.state, self.playing = "idle", None
            return
        self.recent.append(song)
        self.playing = (state, song)
        say_log("music:", state, "-", song.name)
        if DRY:
            self.current_end = now() + 25
            return
        old_index = self.chan
        self.chan = 1 - self.chan
        new = self.channels[self.chan]
        self.sent_volume = self._volume()
        new.set_volume(self.sent_volume)
        snd = self._sound(song)
        follow = self._pick(self.NEXT.get(state, "idle"), song) if state in self.JOINED else None
        if follow is not None:
            # The intro and the pursuit song after it as one sound: queued, the next song starts when the mixer gets to it, and
            # in the game it came 0.22 s late (an NFS Rivals intro, 2026-12-15: a gap before the beat). The state becomes the
            # pursuit song's when the intro has played (tick), and the song after that is queued then.
            first = snd.get_length()
            snd = self.audio.pg.mixer.Sound(buffer=snd.get_raw() + self._sound(follow).get_raw())
            self.joined = (now() + first, self.NEXT[state], follow)
        new.play(snd)
        self._retire(old_index, 120)
        if self.joined is None:
            self._queue_next()

    def _retire(self, index: int, ms: int) -> None:
        """Fade a channel out for good. The song queued on it would start the moment the fade ends (a pursuit song playing
        over the cooldown), so a short silence takes its place in the queue, and tick() stops what still sounds afterwards."""
        ch = self.channels[index]
        if ch.get_busy():
            ch.queue(self.silence)
            ch.fadeout(ms)
            self.retired[index] = now() + ms / 1000 + 0.4

    def _next_state(self, state: str) -> str:
        """The state after a song of `state`: itself for the looping ones, else the one that follows."""
        if state == "busting":
            return self.after_busting or "heat"
        if state in self.LOOPING or (state == "cooldown_low" and self.loop_low):
            return state
        return self.NEXT.get(state, "idle")

    def _queue_next(self) -> None:
        """Queue the song that follows the one playing on the channel."""
        self.queued = None
        if self.playing is None:
            return
        state, song = self.playing
        nxt = self._next_state(state)
        if nxt == "idle" or DRY:
            return
        follow = self._pick(nxt, song)
        if follow is None:
            return
        snd = self._sound(follow)
        self.channels[self.chan].queue(snd)
        self.queued = (nxt, follow, snd)

    def _stop(self) -> None:
        self.playing, self.queued, self.joined = None, None, None
        if not DRY:
            for i in (0, 1):
                self._retire(i, 600)
        self.current_end = 0.0

    def _switched(self) -> bool:
        """The queued song has started on the channel: it becomes the song playing."""
        if self.queued is None:
            return False
        state, song, snd = self.queued
        ch = self.channels[self.chan]
        # the queued song has started when the channel's queue slot is empty again and it still sounds (not `get_sound() is snd`:
        # a folder with one song queues the song that is playing, which would look started at once, on every tick)
        if ch.get_queue() is not None or not ch.get_busy():
            return False
        self.state, self.playing = state, (state, song)
        self.recent.append(song)
        say_log("music:", state, "-", song.name, "(queued)")
        self._queue_next()
        return True

    def tick(self) -> None:
        with self.lock:
            want, self.pending = self.pending, None
        if self._rearm:  # busted came during the busting song: it is queued behind it
            self._rearm = False
            if self.state == "busting" and not DRY:
                self._queue_next()
        if want is not None:
            self._start(want)
        elif self.joined is not None and now() >= self.joined[0]:  # the intro is over: the pursuit song joined behind it plays
            _, state, song = self.joined
            self.joined = None
            self.state, self.playing = state, (state, song)
            self.recent.append(song)
            say_log("music:", state, "-", song.name, "(joined)")
            self._queue_next()
        elif DRY:
            if self.state != "idle" and now() >= self.current_end:
                self._start(self._next_state(self.state))
        elif self.state != "idle":
            if not self._switched() and not self.channels[self.chan].get_busy():
                follow = self._next_state(self.state)  # the song is over and nothing was queued after it
                if follow != "idle":
                    say_log("music: nothing queued after", self.state, "- going on with", follow)
                    self._start(follow)
                else:
                    self.state, self.playing, self.queued = "idle", None, None  # a song that plays once is over
        if not DRY:
            for i in (0, 1):  # a channel that is no longer the music's must be silent once its fade is over
                if (i != self.chan or self.state == "idle") and self.retired[i] and now() > self.retired[i]:
                    self.retired[i] = 0.0
                    self.channels[i].stop()
        target = self._duck_volume() if self.duck else 1.0
        self.level += max(-0.04, min(0.04, target - self.level))
        if not DRY and self.state != "idle":
            volume = self._volume()
            if abs(volume - self.sent_volume) > 0.004:  # not every tick: a volume change takes the audio lock
                self.sent_volume = volume
                self.channels[self.chan].set_volume(volume)


# --- the chatter -----------------------------------------------------------------------------------------------------


AIR_KEY = "AIR@helicopter"  # the helicopter as a speaker: its voice is the profile "air"
# the unit lines the helicopter says too (it has recordings of them): it reports what it sees from above
AIR_SELF_ACTIONS = frozenset({"stuntjump", "stuntroll", "stuntspin", "losing", "bustevaded", "enemycrashed", "hittraffic", "sitrep",
                              "aggressive", "passive", "foundenemy", "roadblockdeployed", "roadblockhit", "roadblockmissed"})


def car_key(model, car=None):
    """A chaser is told apart by its car (the id the game script gives the vehicle), not only by its model: `model@car`."""
    return f"{model}@{car}" if car else model


def car_model(key):
    return key.split("@", 1)[0] if key else key


class Step:
    """One radio transmission: who (voice), the folder (action), what plays before the line (pre: static or an emergency
    tone) and whether the unit gives its callsign first."""

    def __init__(self, voice: str, action: str, pre: str | None = None, model: str | None = None, callsign: bool = False, tags: tuple = (),
                 under: bool = False, prefer: tuple = (), fallback_chance: float = 1.0, within: float | None = None):
        self.voice, self.action, self.pre, self.model, self.callsign, self.tags = voice, action, pre, model, callsign, tags
        # prefer: tags ("=" ones, all of them) of the line this step is really for, looked for in every voice before `tags` is tried; when no voice has
        # one, the more general `tags` line plays with the chance fallback_chance (a line about a hanging bumper, else the generic "parts are coming off")
        self.prefer, self.fallback_chance = prefer, fallback_chance
        self.within = within  # s after what it is about: later it is not said, nor what follows it
        self.under = under  # urgent: no keying chirp, the `pre` clip plays under the line instead of before it


ROADBLOCK_ACTIONS = frozenset({"roadblockdeployed", "roadblockhit", "roadblockmissed"})
ALERT_ACTIONS = frozenset({"dispbreakaway", "multipleunitsdown", "dispatchjammerend"})  # dispatch's "he is getting away" and a unit's "several units down": the emergency tone first
# What Cross says in place of a generic unit line (the lines he has recordings of that fit a unit that is in the chase)
CROSS_SELF_ACTIONS = frozenset({"aggressive", "requestbackup", "losing", "sitrep", "enemycrashed", "bustevaded", "stuntspin", "passive",
                                "closetoenemy", "roadblockmissed", "roadblockhit", "roadblockdeployed", "acknowledgegeneral"})


# Actions a unit voice is judged by when voices are given out: the profiles that have most of them are the ones used first.
CORE = (
    "trafficstopspeeding trafficstoprammed closetoenemy damaged damagedcheckin passive rammedenemy pursuitstartranaway "
    "heat5acknowledge roadblockhit lost heat2 identify"
).split()


IDLE_TALK_SHARE = 0.85  # of the free-roam dispatch talk that is not the rare dispatch exchange: idle talk; the rest reports crimes
BACKUP_MAX_CHASERS = 10  # the most cars the game puts in a chase (felonygetawaydata: maximumNumberOfChasers)
JAM_GRACE = 14.0  # how long after a jam the units stay on static when dispatch's "comms back" line has not played


# The takeover reports are said to the end: a bullhorn line (a unit close, the suspect stopped, busted) or Cross's arrival, which outrank them, wait for
# their turn instead of cutting off the rest of the exchange (the federal takeover was heard as its first line only).
UNCUTTABLE = frozenset({"federal takeover", "state units"})


class Chatter:
    """Queue of sequences of transmissions. A sequence plays whole, one transmission at a time, in the order given."""

    @property
    def air_on(self) -> bool:
        return self._air_on

    @air_on.setter
    def air_on(self, on: bool) -> None:
        """The helicopter is on station: the flag file the Felony Rework reads (it widens the cops' radius while it is there)."""
        self._air_on = on
        if DRY:
            return
        path = Path(self.cfg.get("air_flag") or Path(self.cfg["log"]).parent / "Common" / "UserLuaScripts" / "felonyrework" / "airsupport.txt")
        try:
            path.write_text("return true\n" if on else "return false\n", encoding="ascii")
        except OSError as e:  # (no Felony Rework folder there: the voice goes on without the effect)
            if not getattr(self, "_air_warned", False):
                self._air_warned = True
                say_log(f"air support flag not written ({path}): {e}")

    def __init__(self, cfg: dict, lib: Library, audio: Audio, music: Music):
        self.cfg, self.lib, self.audio, self.music = cfg, lib, audio, music
        self.said_log: SaidLog | None = None  # main sets it: the clips said, for the transcript comparison
        self.queue: list[dict] = []
        self.hold = False  # a cutscene is running: nothing new is started, what is queued waits
        self.hold_since = 0.0
        self.cv = threading.Condition()
        self.cool: dict[str, float] = {}
        self.units: dict[str, str] = {}  # car (model@id, or a model alone) -> its voice profile, kept for the pursuit
        self.active: list[str] = []  # the cars seen in the pursuit (the recent ones)
        cops = lib.profiles("cop")
        score = {c: sum(lib.has(c, a) for a in CORE) for c in cops}
        best = max(score.values(), default=0)
        self.cops = cops
        self.wide = [c for c in cops if score[c] >= best - 2] or cops  # the voices with the widest coverage
        self.feds = lib.profiles("fed")
        self.kinds: dict[str, str] = {}  # model id -> corvette | swat | interceptor | regular | base (from the game)
        self.fed_units: dict[str, str] = {}
        self.heat = 0
        self.jam_until = 0.0  # comms are jammed: every unit plays static
        self.cross_models: set[str] = set()  # the model of Cross's car while he is in (or about to join) the chase: it speaks with his voice
        self.cross_keys: set[str] = set()  # Cross's car, once the game has told which it is
        self.air_on = False  # the helicopter is on station: it speaks for part of the unit lines
        self.air_share = 0.32  # the share of a generic unit line it says while it is there
        self.cross_share = 0.5  # the same for Cross (a fair share of five units is 0.2): more than the others, not all
        self.jam_open = False  # ...and stay jammed past that until dispatch's "comms back" line has played (or JAM_GRACE passes)
        self.busy = False  # a sequence is being played (or its gap is running)
        self.current: dict | None = None
        self.generation = 0  # raised when a pursuit ends: older queued lines are dropped

    # -- voices
    def resolve(self, model: str | None) -> str | None:
        """Which car speaks: a car named as such, else one of the cars of that model in the chase (any car for no one in particular)."""
        if model is None:
            return random.choice(self.active) if self.active else None
        if "@" in model:  # (a car named as such, or the helicopter)
            return model
        same = [k for k in self.active if car_model(k) == model]
        return random.choice(same) if same else model

    def unit_voice(self, model: str | None) -> str:
        model = self.resolve(model)
        if model == AIR_KEY:
            return "air"
        if model in self.cross_keys or (not self.cross_keys and car_model(model) in self.cross_models):  # Cross himself, at any level (the federal voices from level 5 are not his)
            return "cross"
        # a federal car (from felony level 5 every car, and an interceptor or SWAT truck at any level: a Corvette below 5 is Cross's, no fed) has any of the usual
        # voices, the two federal ones (fed1, fed2) FED_VOICE_SHARE of the time; the patrol cars keep the patrol voices
        if self.feds and (self.heat >= 5 or self.kinds.get(car_model(model) or "") in ("interceptor", "swat")):
            if model is None:
                return self.fed_voice()
            if model not in self.fed_units:
                self.fed_units[model] = self.fed_voice(taken=set(self.fed_units.values()))
            return self.fed_units[model]
        if model is None:
            return random.choice(self.wide) if self.wide else "dispatch"
        if model not in self.units:
            taken = set(self.units.values())
            free = [c for c in self.wide if c not in taken] or [c for c in self.cops if c not in taken] or self.wide
            self.units[model] = random.choice(free)
        return self.units[model]

    FED_VOICE_SHARE = 0.65  # the chance a federal car's voice is fed1 or fed2, not one of the usual patrol voices

    def fed_voice(self, ok: list[str] | None = None, taken: set[str] = frozenset()) -> str:
        """A voice for a federal car: fed1 or fed2 with a flat FED_VOICE_SHARE, else a patrol voice (the widest-coverage ones). A voice
        nobody else has is preferred within its group; `ok` limits the choice to voices that have the lines needed."""
        feds = [f for f in self.feds if ok is None or f in ok]
        usual = [c for c in self.wide if ok is None or c in ok] or [c for c in self.cops if ok is None or c in ok]
        group = feds if feds and (not usual or random.random() < self.FED_VOICE_SHARE) else usual
        return random.choice([v for v in group if v not in taken] or group or self.feds)

    def ensure_voice(self, model: str | None, actions: tuple) -> None:
        """The unit's voice has every one of `actions`: else the unit gets another voice that has them (a free one first), kept for the
        pursuit. For the cop who pulls a driver over: the patrol voices 4, 5, 6, 10, 11 and 12 have no traffic stop lines."""
        if not model:
            return
        voice = self.unit_voice(model)
        if all(self.lib.has(voice, a) for a in actions):
            return
        federal = model in self.fed_units
        taken = {v for m, v in {**self.units, **self.fed_units}.items() if m != model}
        if federal:
            ok = [c for c in self.feds + self.cops if all(self.lib.has(c, a) for a in actions)]
            if ok:
                self.fed_units[model] = self.fed_voice(ok, taken)
            return
        ok = [c for c in self.cops if all(self.lib.has(c, a) for a in actions)]
        free = [c for c in ok if c not in taken] or ok
        if free:
            self.units[model] = random.choice(free)

    BRAKE_ACTIONS = ("busting", "stuntspin")  # the folders that hold lines about the suspect on the brakes (tagged "brake")

    def brake_speaker(self, prefer: str | None = None, extra: tuple = ()) -> tuple[str | None, str | None]:
        """(a unit in the pursuit, the folder) whose own voice has a brake line: the nearest unit, `prefer`, first. A unit keeps its voice,
        so a line only a few voices have is said by one of them, or not at all."""
        for m in ([prefer] if prefer else []) + list(self.active) + list(extra):
            if not m:
                continue
            voice = self.unit_voice(m)
            have = [(a, len([f for f in self.lib.files(voice, a) if "brake" in self.lib.tags.get(f"{voice}/{a}/{f.name}", ())])) for a in self.BRAKE_ACTIONS]
            have = [(a, n) for a, n in have if n]
            if have:
                return m, random.choices([a for a, _ in have], [n for _, n in have])[0]
        return None, None

    def candidates(self, step: Step, used: frozenset | set = frozenset()) -> list[str]:
        out = self._candidates(step, used)
        if step.action.startswith("heat5") and step.voice in ("self", "other"):  # only the patrol cops 1 to 3 have these answers
            out += [c for c in self.cops if c not in out]
        return out

    def _candidates(self, step: Step, used: frozenset | set = frozenset()) -> list[str]:
        """The voices to try for a line, best first: the unit's own, then the others that have the folder."""
        v = step.voice
        if v == "self":
            mine = self.unit_voice(step.model)
            # the unit's own voice; if it has no such line the voices of the other units in the pursuit; only then any other voice
            present = list(dict.fromkeys(self.unit_voice(m) for m in self.active))
            others = [c for c in present if c != mine]
            random.shuffle(others)
            pool = self.feds if mine in self.feds else self.cops
            rest = [c for c in pool if c != mine and c not in present]
            random.shuffle(rest)
            return [mine, *others, *rest]
        if v == "other":
            mine = self.unit_voice(step.model) if step.model else None
            # another unit than the ones that already spoke in this sequence (a unit does not answer himself: with one unit in the
            # pursuit there is nobody to answer, and the reply is left out; the heat 5 exchange has stand-in patrol voices)
            others = [v for v in dict.fromkeys(self.unit_voice(m) for m in self.active) if v != mine and v not in used]
            if not others and not step.action.startswith("heat5"):
                return []
            pool = self.feds if self.heat >= 5 and self.feds else self.cops
            rest = [c for c in pool if c != mine and c not in others and c not in used]
            random.shuffle(rest)
            random.shuffle(others)
            return [*others, *rest, *([mine] if mine and mine not in used else [])]
        if v == "cross":
            return ["cross", "dispatch"]
        if v == "fed":
            feds = list(self.feds)
            random.shuffle(feds)
            return [*feds, "cross"]
        return [v]

    def can(self, steps: list[Step]) -> bool:
        """Every step of a chain has a recording from a voice that may say it now (federal voices have fewer lines)."""
        return all(any(self.lib.has(v, st.action) for v in self.candidates(st)) for st in steps)

    # -- queue
    def ready(self, key: str, seconds: float) -> bool:
        if now() < self.cool.get(key, 0):
            return False
        self.cool[key] = now() + seconds
        return True

    def cancel_unit(self, unit: str) -> None:
        """A unit is down: its hit line is dropped from the queue and stopped if it is being said."""
        with self.cv:
            self.queue = [q for q in self.queue if not (q.get("unit") == unit or (q["prio"] < P_CRITICAL and q["label"] == "damaged check-in"))]
            cur = self.current
            if cur is not None and (cur.get("unit") == unit or (cur["prio"] < P_CRITICAL and cur["label"] == "damaged check-in")):
                cur["abort"] = True  # (what the unit was saying, a bullhorn too, and anybody asking whether units are all right: nobody is, now)

    HIT_LINES = ("cop rammed by the suspect", "traffic stop (rammed)")
    HIT_STATIC = 0.35  # s of the static before those lines (whole, 0.9 on average and up to 1.3, the unit answered late); the game reports a
    # wreck about 0.1 s after the hit, so there is still time to say the unit-down line instead

    def hit_was_wreck(self, unit: str) -> bool:
        """A unit is down while the static before its "he hit me" line is still on the air: the line that follows is the unit-down one
        (_loop looks when the static is over). False when no such line is in its static."""
        with self.cv:
            cur = self.current
            if cur is None or not cur.get("in_static") or not cur["label"].startswith(self.HIT_LINES):
                return False
            if unit not in (cur.get("unit"), cur["steps"][0].model):
                return False
            cur["wrecked"] = True
            return True

    def pending(self, labels: tuple) -> bool:
        """Whether a line with a label that starts with one of these is queued or being said."""
        with self.cv:
            items = list(self.queue) + ([self.current] if self.current is not None else [])
            return any(str(q.get("label", "")).startswith(labels) for q in items)

    def enqueue(self, steps: list[Step], prio: int = P_EVENT, max_age: float = 10.0, label: str = "", interrupt: bool = False,
                unit: str | None = None) -> None:
        if not self.cfg.get("chatter", True):
            return
        for step in steps:  # the car that speaks is settled now, so every pick of its voice agrees
            if step.model:
                step.model = self.resolve(step.model)
            elif step.voice == "self" and self.air_on and step.action in AIR_SELF_ACTIONS and self.lib.has("air", step.action) \
                    and random.random() < self.air_share:
                step.model = AIR_KEY  # the helicopter says it, like any unit would
            elif step.voice == "self" and self.cross_keys and step.action in CROSS_SELF_ACTIONS and random.random() < self.cross_share:
                step.model = next(iter(self.cross_keys))  # Cross says it more often than a unit would
        with self.cv:
            if prio >= P_EVENT:  # an event clears the idle free-roam talk that has not started; everything else that waits keeps its turn
                self.queue = [q for q in self.queue if q["prio"] > P_IDLE]
            if len(self.queue) >= 4:
                lowest = min(self.queue, key=lambda q: q["prio"])
                if lowest["prio"] >= prio:
                    return
                self.queue.remove(lowest)
            self.queue.append(
                {"steps": steps, "prio": prio, "born": now(), "max_age": max_age, "gen": self.generation, "label": label, "abort": False, "yield": False,
                 "unit": unit}
            )
            cur = self.current
            if cur is not None:
                # only a line that opens with static (a hit, a unit down) cuts what is being said, at once; any other line waits for the clip
                # (with interrupt it goes on right after that clip, the rest of a less important talk is dropped)
                if interrupt and steps and steps[0].pre == "static" and prio > cur["prio"]:
                    cur["abort"] = True
                elif prio >= cur["prio"] + 2 or (interrupt and prio > cur["prio"] and cur["label"] not in UNCUTTABLE):  # an important line goes before a routine one: the clip being said ends, the rest of its talk is dropped
                    cur["yield"], cur["cut_by"] = True, f"{label} (prio {prio})"
                elif prio >= P_CRITICAL and prio > cur["prio"] and cur["label"] not in UNCUTTABLE:  # a critical line waits for no one: the line
                    cur["yield"], cur["cut_by"] = True, f"{label} (prio {prio})"  # that is being said ends, the rest of its sequence is dropped
            self.cv.notify()

    def set_hold(self, on: bool) -> None:
        """Hold the talk for a cutscene (the line being said stops, the queued talk waits) and let it go after it: what waited is
        as new as the moment the cutscene ended."""
        with self.cv:
            self.hold = on
            self.hold_since = now()
            if on:
                if self.current is not None and self.current["prio"] < P_CRITICAL:
                    self.current["abort"] = True
            else:
                for q in self.queue:
                    q["born"] = now()
            self.cv.notify_all()

    def cancel_labels(self, labels: tuple, stop_now: bool = False) -> None:
        """Drop the queued talk with one of these labels and stop it if it is being said (the moment it was for has passed):
        the clip ends first, or at once with stop_now."""
        with self.cv:
            self.queue = [q for q in self.queue if q["label"] not in labels]
            if self.current is not None and self.current["label"] in labels:
                self.current["abort" if stop_now else "yield"] = True  # (the rest is dropped)
                self.current["cut_by"] = "cancel of " + self.current["label"]

    def cancel_all(self, stop_now: bool = True) -> None:
        """A pursuit ended: what was queued is dropped and (stop_now) what is being said stops."""
        with self.cv:
            self.generation += 1
            self.queue.clear()
            if self.current is not None and stop_now:
                self.current["abort"] = True

    # -- playback
    def _wait(self, line: dict, seconds: float) -> None:
        """A gap between two transmissions: it ends the moment the line is cut (abort / yield) or a pursuit ends."""
        end = now() + seconds
        while now() < end and not line["abort"] and not line["yield"] and line["gen"] == self.generation:
            nap(0.05)

    def _clips(self, step: Step, used: frozenset | set = frozenset()) -> tuple[list[Path], str | None]:
        if step.action == "dispatchjammerend":
            self.jam_open = False
        elif step.voice != "dispatch" and (now() < self.jam_until or (self.jam_open and now() < self.jam_until + JAM_GRACE)):
            # comms down: only static; the units stay on it until dispatch has said they are back
            return [c for c in (self.lib.pick("misc", "static"), self.lib.pick("misc", "radiooff")) if c], None  # (no key-up chirp before static: it is lost in it and sounds like a delay)
        line = voice = None
        if step.prefer:
            for voice in self.candidates(step, used):
                line = self.lib.pick(voice, step.action, step.prefer)
                if line:
                    break
            if line is None and random.random() >= step.fallback_chance:
                return [], None  # (no line of this part, and the dice say no to the general one)
        if line is None:
            for voice in self.candidates(step, used):
                line = self.lib.pick(voice, step.action, step.tags)
                if line:
                    break
        if line is None and step.action in ROADBLOCK_ACTIONS:
            # dispatch has no recording of the roadblock hit and miss, and few units have the "approaching" ones: a unit says it, and
            # without the tags if need be, rather than the moment passing in silence
            for voice_name, tags in ((step.voice, step.tags), ("self", step.tags), ("self", ())):
                alt = Step(voice_name, step.action, step.pre, step.model, step.callsign, tags, step.under)
                for voice in self.candidates(alt, used):
                    line = self.lib.pick(voice, step.action, tags)
                    if line:
                        break
                if line:
                    break
        if line is None:
            return [], None
        clips = []
        chirp = None if step.under or step.pre == "static" else self.lib.pick("misc", "chirpgeneric")  # a line that opens with static has no chirp before it: it is lost in the static and only sounds like a delay
        if chirp:
            clips.append(chirp)
        pre_name = "emergency" if step.action in ALERT_ACTIONS else step.pre  # these lines always come with the emergency tone
        if pre_name:
            pre = self.lib.pick("misc", pre_name)
            if pre:
                clips.append(pre)  # (the static or the tone is played to its end: the unit speaks the moment it is over)
        head, tail = AROUND.get(step.action, ((), ()))
        if step.callsign:
            head = ("identify", *head)
        for folder in head:
            clip = self.lib.pick(voice, folder)
            if clip:
                clips.append(clip)
        clips.append(line)
        for folder in tail:
            clip = self.lib.pick(voice, folder)
            if clip:
                clips.append(clip)
        off = self.lib.pick("misc", "radiooff")
        if off:
            clips.append(off)
        return clips, voice

    def run(self) -> None:
        """The talk thread: whatever goes wrong with one line, the thread goes on (a dead thread is a silent radio)."""
        while True:
            try:
                self._loop()
            except Exception:  # noqa: BLE001
                say_log("chatter: error, going on:", traceback.format_exc().strip().splitlines()[-1])
                self.music.duck = False
                with self.cv:
                    self.current = None
                self.busy = False
                nap(0.5)

    def _loop(self) -> None:
        while True:
            with self.cv:
                while True:
                    ready = [q for q in self.queue if not self.hold or q["prio"] == P_CRITICAL]  # the end of a pursuit speaks over its cutscene
                    if ready:
                        break
                    self.cv.wait()
                best = max(ready, key=lambda q: (q["prio"], -q["born"]))
                self.queue.remove(best)
                if best["gen"] != self.generation or now() - best["born"] > best["max_age"]:
                    continue  # stale: the moment it was for has passed
                self.current = best
            say_log("chatter:", best["label"])
            self.busy = True
            spoken: set[str] = set()  # the unit voices that spoke in this sequence: none of them answers another
            for n, step in enumerate(best["steps"]):
                if best["abort"] or best["yield"] or best["gen"] != self.generation:
                    say_log(f"   (cut before step {n + 1} of {len(best['steps'])}: " + ("aborted" if best["abort"] else "yielded" if best["yield"] else "pursuit over") + ")")
                    break
                if n and best["prio"] < P_CRITICAL and now() - best["born"] > best["max_age"] + STALE_EXTRA:
                    break  # the rest of it would be said long after what it is about
                if step.within is not None and now() - best["born"] > step.within:
                    break
                clips, voice = self._clips(step, spoken)
                self.audio.warm([c[1] if isinstance(c, tuple) else c for c in clips])
                if voice and step.voice in ("self", "other", "cross", "fed") and voice != "dispatch":
                    spoken.add(voice)
                if not clips:
                    if n == 0:
                        say_log("   (no recording for", step.action + "; the sequence is dropped)")
                        break  # nothing to reply to
                    continue
                self.music.duck = True
                best["in_static"] = n == 0 and step.pre == "static" and best["label"].startswith(self.HIT_LINES)
                clips = collections.deque(clips)
                first = True
                while clips:
                    if not first and best["in_static"]:  # the static is over: is the unit that was hit still there?
                        with self.cv:
                            best["in_static"] = False
                        if best.get("wrecked"):
                            down, down_voice = self._clips(Step("self", "wreck", "static", model=step.model, under=True))
                            if down:
                                say_log("   (that hit wrecked it: unit down)")
                                clips, voice, best["steps"] = collections.deque(down), down_voice, best["steps"][:1]
                    first = False
                    clip = clips.popleft()
                    if isinstance(clip, tuple):  # the static under the line: started, not waited for
                        self.audio.play_fx(clip[1])
                        continue
                    limit = self.HIT_STATIC if best["in_static"] else 0.0
                    played = self.audio.play_voice(clip, lambda: best["abort"] or best["gen"] != self.generation, limit)
                    if self.said_log is not None:
                        self.said_log.said(self.heat, best["label"], step.action, voice, clip, not played)
                    if not played:
                        break
                    if best["yield"]:
                        say_log(f"   (yielded in step {n + 1} of {len(best['steps'])}; cut by: {best.get('cut_by', '?')})")
                        break
                self.music.duck = False
                if not best["abort"] and not best["yield"]:
                    self._wait(best, random.uniform(0.5, 1.4))
            self.music.duck = False
            with self.cv:
                self.current = None
            if not best["abort"] and not best["yield"]:
                self._wait(best, random.uniform(1.0, 2.5))
            self.busy = False


# --- the director ----------------------------------------------------------------------------------------------------


class Director:
    """Turns events into chatter and music."""

    def __init__(self, cfg: dict, chatter: Chatter, music: Music):
        self.cfg, self.chatter, self.music = cfg, chatter, music
        self.alive_at = -1e9  # last "[Scanner] alive" heartbeat: the game prints it while the player drives in the world
        self.next_idle = now() + random.uniform(*cfg["idle_chatter_seconds"])
        self.next_dispatch_idle = now() + random.uniform(*cfg["dispatch_idle_seconds"])
        self.quiet_until = 0.0  # no free-roam talk before this (just after a pursuit)
        self.cut_until = 0.0  # no talk during the game's cutscenes
        self.cop_over_until = 0.0  # the player's cop pursuit has just ended: the game's own level and census lines of its end are not a new pursuit
        self.cross_due = 0.0  # when Cross may announce himself (after the level lines)
        self.open_due = 0.0  # a cop pursuit's opening lines wait for the game's start cutscene: when they are due at the latest
        self.last_hit = 0.0  # when the player's car was last hit hard (a part may come off)
        self.in_garage = False  # the player is in a garage (the game prints "garage in" and "garage out")
        self.resume_cooldown_at = 0.0  # when the cooldown songs come back after a garage visit that did not complete the escape
        self._reset_pursuit()

    def _reset_pursuit(self) -> None:
        self.in_pursuit = False
        self.begun = False  # the pursuit proper has begun (felony level 1, or "resisting arrest"); before it a cop only warns
        self.heat = 0
        self.searching = False
        self.escaped = False
        self.started_at = 0.0
        self._set_repair(False)  # escaped in a damaged car: the cops stay on the lookout until it is repaired
        if not hasattr(self, "cut_events"):
            self.cut_events = False  # the game reports cutscenes as they start and end (else only the state line says): kept across pursuits
            self.in_cutscene = False
            self.spotted_until = 0.0
        self.intro_at = 0.0  # a chase that began with a spot: when its intro is due
        self.panel_first: dict = {}
        self.panel_last: dict = {}
        self.panel_base: dict = {}  # car -> how many readings
        self.panel_latest: dict = {}  # car -> its last panel reading (model, who, present, mode 3): what is told again once the suspect is found
        self.panel_seen: dict = {}  # car -> (the panels already said to hang, to be gone)
        self.loose_wait: dict = {}  # (car, bit) -> (when, part): a part that hangs is said only once it has hung for LOOSE_DEBOUNCE s
        self.panel_live_at = -1e9  # when the last panel state came
        self.last_part_said = -1e9
        self.last_generic_damage = -1e9
        self.cop_mode = False  # the player is a cop in this pursuit (the suspect is the AI car the state lines are about)
        self.feds_here = False  # an interceptor or a SWAT truck is in this pursuit
        self.takeover_said = False  # the federal takeover was announced in this pursuit
        self.state_said = False  # ... and the state units' arrival
        self.cross_here = False  # Cross's car is in the chase
        self.cross_said = False  # ...and he has said who he is
        self.cross_due = 0.0
        self.transition_due = False  # the felony level rose during a search: the transition song is owed once he is found
        self.heli = None  # the helicopter on station: a dict (see _heli_spawn); it is no unit of the game, only a voice
        self.chatter.air_on = False
        self.heli_used: set[int] = set()  # the felony levels it has been here for (or gone down): once per level
        self.heli_next_roll = 0.0
        self.state_rule = False  # the game raised the felony level to 3 for a fast car: the state units' announcement is due
        self.takeover_waits = False  # the feds are in, but the suspect is being searched for: announced when he is found
        self.hit_said: dict[str, float] = {}  # unit model -> when it last reported being hit
        self.wrecked_at: dict[str, float] = {}  # car -> when it was wrecked: a unit that is down says nothing about being hit
        self.last_burst: dict[str, float] = {}
        self.panel_roles = getattr(self, "panel_roles", {})  # car model -> {panel bit: role}, kept across pursuits
        self.fine_paid = False  # the "escaped" prompt that follows is a paid fine
        self.reported_spot = False  # a patrol cop recognised a reported vehicle: he found a wanted suspect, there is no traffic stop
        self.stop_acked = False  # dispatch has acknowledged a traffic stop
        self.stop_warned = 0.0  # when a cop last warned the driver (a traffic stop): "he is pulling over" follows if the car slows
        self.stop_fine = False
        self.slow_since: float | None = None  # since when the car has been slow with cops about
        self.rammed_at = -1e9  # the last time the suspect rammed a cop in the warning phase
        self.st: dict | None = None  # the last "[Scanner] state" line, as numbers
        self.wrecks: collections.deque = collections.deque(maxlen=4)
        self.downs: list[float] = []  # when units went down lately
        self.wiped_due = 0.0  # when the last unit says that he is the last
        self.stopped_since: float | None = None
        self.stop_said = False
        self.near_since: float | None = None
        self.far_since: float | None = None
        self.next_ambient = 0.0
        self.next_losing_update = 0.0
        self.rb_waiting = False  # a roadblock has spawned and has not been announced
        self.rb_announced = False
        self.rb_min = 1e9  # the closest the player has come to the roadblock
        self.rb_resolved = True
        self.cop_hit_t = -1e9  # when he last hit a cop
        self.rb_none = False  # the game's last try built nothing
        self.rb_last, self.rb_last_t = -1.0, 0.0  # the last distance to the roadblock the state line gave, and when
        self.spikes_planned = False  # the next roadblock comes with a spike strip: the unit that asks for it asks for spikes
        self.spikes_spin_until = 0.0
        self.rb_spikes = ""  # the side the roadblock's spike strip is on: left | middle ("" when it has none)
        self.rb_gap = ""  # where the roadblock has its opening: left | middle ("" when not known)
        self.rb_cars: set[str] = set()  # the ids of the roadblock's cars (the game script logs each one as it spawns): a hit on one is the roadblock hit, chaser or not
        self.rb_outcome: bool | None = None  # what the game did when it last tried to build a roadblock (True: built)
        self.joins = 0  # units that joined the pursuit
        self.losing_at = 0.0  # when "he is getting away" is due (the search has lasted)
        self.losing_said = False  # it was said: "found him again" follows when he is
        self.found_at = 0.0  # when "found him again" was said last
        self.struck_at = -1e9  # when a cop last went for the suspect
        self.last_copram = -1e9  # when a unit last said it hit the suspect
        self.cooldown_music_at = 0.0  # when the cooldown song is due (he has been lost long enough)
        self.followup: tuple | None = None  # (what was asked for, when a unit asks after it, the joins then): units or a roadblock that was approved
        self.backup_coming: int | None = None  # the joins when backup was approved: the next unit to join is that backup
        self.backup_asked: tuple[float, int] | None = None  # (when a unit asked for backup, the joins then)
        self.jam_end_said = True
        self.chatter.heat = 0
        self.chatter.kinds.clear()
        self.chatter.fed_units.clear()
        self.panel_latest.clear()
        self.chatter.jam_until = 0.0
        self.chatter.jam_open = False

    # -- helpers
    def say(self, key, cool, steps, prio=P_EVENT, age=None, label="", interrupt=False, unit=None):
        """unit: the car the line is about (a hit, a unit down): its cooldown is its own, so another unit's line is not held back by it."""
        if now() < self.cut_until and not self.cut_events:
            return  # a cutscene is running (known only from the state line: the talk is dropped)
        if self.chatter.ready(f"{key}:{unit}" if unit else key, cool):
            self.chatter.enqueue(steps, prio, LINE_AGE.get(key, DEFAULT_AGE) if age is None else age, label or key, interrupt, unit)

    BURST_GAP = 1.2  # s between two unit-down lines, however many units are down
    HIT_GAP = 10.0  # s after a unit has called out a hit before another unit calls one out

    def _burst_ok(self, kind: str) -> bool:
        """Hits and units down are not held back by the usual cooldown (each unit has its own), but not said on top of each other."""
        t = now()
        if t - self.last_burst.get(kind, -1e9) < (self.HIT_GAP if kind == "hit" else self.BURST_GAP):
            return False
        self.last_burst[kind] = t
        return True

    def want_music(self, state: str) -> None:
        if self.in_garage and state.startswith("cooldown"):  # in a garage the cooldown songs stay off (the escape is being completed)
            return
        if self.cfg.get("music", True):
            self.music.go(state)

    def touch(self, model) -> None:
        if model and model not in self.chatter.active:
            self.chatter.active.append(model)
            del self.chatter.active[:-8]

    def quiet(self) -> None:
        """The pursuit is over: nothing queued, nothing being said, no idle talk for a while."""
        self.chatter.cancel_all(stop_now=True)
        self.chatter.cool.clear()
        self.quiet_until = now() + self.cfg["after_pursuit_quiet_seconds"]

    # -- events
    def handle(self, name: str, args: tuple) -> None:
        fn = getattr(self, "on_" + name, None)
        if fn:
            fn(*args)

    @property
    def in_world(self) -> bool:
        return now() - self.alive_at < 20

    def on_session_start(self):
        """The game (re)started: back to the menu."""
        if getattr(self.chatter, "said_log", None) is not None:
            self.chatter.said_log.new_session()  # each game session's lines in a file of their own
        self.alive_at = -1e9
        self._reset_pursuit()
        self.chatter.cancel_all()
        self.chatter.cool.clear()
        self.want_music("idle")

    def on_alive(self):
        if not self.in_world:  # just entered the world: the first free-roam talk is a while off
            self.next_idle = now() + random.uniform(*self.cfg["idle_chatter_seconds"])
            self.next_dispatch_idle = now() + random.uniform(*self.cfg["dispatch_idle_seconds"])
        self.alive_at = now()

    def on_pursuit_start(self):
        if self.in_pursuit:
            return
        # a cop pursuit has just ended (busted, wrecked, escaped): what the game prints as it ends is not a new pursuit. But this comes of "Trying To
        # Lose The Cops" too, which it says only of a player who is chased: some seconds later he is (a staged chase joined as the suspect 39 s
        # after one as the cop had no music for 21 s, 2026-12-28). A level alone still starts nothing (on_heat).
        if now() < self.cop_over_until - self.COP_OVER_QUIET + self.COP_OVER_ECHO:
            return
        self.cop_over_until = 0.0
        self.chatter.cancel_labels(self.SEARCH_TALK + self.LOST_TALK)  # a new pursuit: the old search and lost talk is out of date
        self._reset_pursuit()
        # a new pursuit starts at level 1 (its felony line raises it): the music's level was still the last pursuit's, so a chase
        # that opened before its level line (a fine prompt timing out after a felony 4 escape) played the level 4 song for a moment
        self.music.heat = 1
        self.in_pursuit, self.started_at = True, now()
        self.spotted_until = now() + self.SPOTTED_SECONDS  # the opening sequence: nothing below critical is said until it is over
        self._update_hold()
        if (self.music.pending or self.music.state) in ("cooldown_low", "cooldown_high"):
            self.want_music("idle")  # spotted again (the repair wait, the search): the cooldown music stops with the sequence, the intro comes with the chase
        self.next_ambient = now() + 12
        self.chatter.units.clear()
        self.chatter.active.clear()
        self.chatter.cross_models.clear()
        self.chatter.cross_keys.clear()
        self.music.choose_theme()

    @staticmethod
    def _bits(chunks: list[str]) -> set[int]:
        """The panels (bit numbers) set in a 64-bit mask given as four 16-bit chunks, lowest first."""
        out: set[int] = set()
        for c, v in enumerate(chunks[:4]):
            if v.isdigit():
                out |= {16 * c + b for b in range(16) if int(v) >> b & 1}
        return out

    # The role of a panel (the word at +0x0A of its record, the same numbers as damage/core.py's ROLES) and the part a line can name for it.
    PANEL_PART = {35: "bumper", 36: "bumper", 33: "fender", 34: "fender", 4: "hood", 5: "trunk", 124: "trunk",
                  31: "door", 32: "door", 54: "door", 55: "door", 52: "door", 53: "door"}
    PART_GAP = 5.0  # s between two lines about the parts of the suspect's car
    GENERIC_PART_CHANCE = 0.5  # that a part with no line of its own hanging off is told with the general one
    LOOSE_AGE = 120.0  # s a line about a hanging part may wait for its turn (it is dropped at once when the part falls off)
    LOOSE_DEBOUNCE = 3.0  # s a part must hang before it is said to: most fall off within seconds, and the unit said "hanging" of a part that was gone by the time it spoke

    def on_panelrec(self, model, values):
        """One record of the panel table of a car model (the probe prints them once per model): its role and the bit of the panel's masks.
        The 20 numbers are the record's number, the count, then 18 dwords as 32-bit floats (a whole number is a tiny float, NaN is -1)."""
        dwords = []
        for v in values.split(","):
            try:
                f = float(v)
                dwords.append(struct.unpack("<I", struct.pack("<f", f))[0] if f == f else 0xFFFFFFFF)
            except (ValueError, OverflowError, struct.error):
                dwords.append(0xFFFFFFFF)
        if len(dwords) < 14:
            return
        d = dwords[2:]
        role, bit = d[2] >> 16, d[10] >> 16
        roles = self.panel_roles.setdefault(model, {})
        if role in self.PANEL_PART or bit not in roles:
            roles[bit] = role

    def _panel_events(self, car, model, who, present, m3):
        """A panel of the suspect's car goes to mode 3 (it hangs) or is removed (it fell off): the unit says it, about that part."""
        first = self.panel_first[(car, "pv")]
        gone = first - present
        seen = self.panel_seen.setdefault(car, (set(), set()))
        seen[0].intersection_update(m3 - gone)  # a part that is whole again (a repair) can hang or fall off anew, and be said again
        seen[1].intersection_update(gone)
        events = [(b, "loose") for b in sorted(m3 - gone - seen[0])] + [(b, "gone") for b in sorted(gone - seen[1])]
        if who == "S" and self.begun and self.panel_base.get(car) and self.searching:
            return  # out of sight: nothing is said, and nothing is marked as said: it is told when the suspect is found again
        for b, state in events:
            (seen[0] if state == "loose" else seen[1]).add(b)
        if who != "S" or not self.begun or not self.panel_base.get(car):
            return  # (the first reading is the baseline: a car that began damaged says nothing of the parts it already lacks)
        for bit, state in events:
            part = self.PANEL_PART.get(self.panel_roles.get(model, {}).get(bit, -1))
            if state == "gone":
                self.loose_wait.pop((car, bit), None)  # (it fell off before it was said to hang)
                self.chatter.cancel_labels((f"part loose: {car}:{bit}",), stop_now=True)  # (what was to be said of it hanging is out of date: not even the clip that has begun)
            if part is None:
                continue
            if state == "loose":  # said once it has hung a few seconds (_loose_tick), if it is still hanging then
                self.loose_wait[(car, bit)] = (now() + self.LOOSE_DEBOUNCE, part)
            elif now() - self.last_part_said >= self.PART_GAP:  # a part that falls off is said at once
                self.last_part_said = now()
                self.say(f"part:gone:{part}", 8, [Step("self", "enemycrashed", tags=(part, "parts", "=gone"), prefer=("=gone", "=" + part, "parts", "major", "minor"))], prio=P_EVENT, age=12,
                         label=f"part gone: {part}")

    def _loose_tick(self, t: float) -> None:
        """The parts that have hung long enough: said, when they hang still (a part gone meanwhile is dealt with as gone), queued like any talk and kept a
        long time: it waits for a quiet moment, unless the part falls off first."""
        for (car, bit), (due, part) in list(self.loose_wait.items()):
            if t < due:
                continue
            del self.loose_wait[(car, bit)]
            latest = self.panel_latest.get(car)
            if not latest or not (self.in_pursuit and self.begun) or self.searching:
                continue
            _, who, present, m3 = latest
            gone = self.panel_first.get((car, "pv"), present) - present
            if who != "S" or bit not in m3 or bit in gone:
                continue
            # the line of this very part when any voice has one; else a general "something is coming off" line, by chance
            self.say(f"part:loose:{part}", 8, [Step("self", "enemycrashed", tags=(part, "parts", "=loose"), prefer=("=loose", "=" + part, "parts", "major", "minor"),
                                                      fallback_chance=self.GENERIC_PART_CHANCE)], prio=P_EVENT, age=self.LOOSE_AGE,
                     label=f"part loose: {car}:{bit}")

    def _panel_retry(self) -> None:
        """Parts that hung or fell off while the suspect was out of sight: said now that he is seen again (a reading comes only when the
        panels change, so the last one is looked at again)."""
        if self.in_pursuit and self.begun and not self.searching:
            for car, (model, who, present, m3) in self.panel_latest.items():
                if who == "S":
                    self._panel_events(car, model, who, present, m3)

    FOLLOWUP_WAIT = (30.0, 55.0)  # s after an approved request until a unit asks where it is (unless it has come)

    def _expect(self, kind: str) -> None:
        self.followup = (kind, now() + random.uniform(*self.FOLLOWUP_WAIT), self.joins)

    def _followup_tick(self, t: float) -> None:
        """A request that dispatch approved and that has not shown: a unit asks for its status, dispatch answers."""
        if self.followup is None:
            return
        kind, due, joins = self.followup
        if not (self.in_pursuit and self.begun) or self.searching or (kind == "units" and self.joins > joins):
            self.followup = None  # (the chase is over or lost, or the units have come)
            return
        if t < due or self.chatter.queue or self.chatter.busy:
            return
        self.followup = None
        answer = Step("dispatch", "backupontheway") if kind == "units" else Step("dispatch", "dispatchacknowledgerequest")
        self.say("followup", 40, [Step("self", "requestbackup", tags=(f"=status_{kind}",)), answer], prio=P_AMBIENT, age=30,
                 label=f"follow-up on the {kind} request")

    def on_panels(self, car, model, who, damage, pv, sv, w):
        """The panel state of a car (the plugin dsf_panelstate, the felony rework's probe): logged when it changes, for finding out what the
        states mean (mode 2 / mode 3 / removed against the damage and what is seen in the game). Nothing says it yet."""
        for name, raw in (("pv", pv), ("sv", sv)):
            v = raw.split(",")
            if len(v) < 13 or v[0] != "1":
                continue
            present, m2, m3 = self._bits(v[1:5]), self._bits(v[5:9]), self._bits(v[9:13])
            first = self.panel_first.setdefault((car, name), present)  # what the car had when first read
            if name == "pv":
                self.panel_base[car] = self.panel_base.get(car, 0) + 1  # (the first reading of a car is only the baseline)
                self.panel_live_at = now()
                self.panel_latest[car] = (model, who, present, m3)
                if self.panel_base[car] > 1:
                    self._panel_events(car, model, who, present, m3)
            state = (sorted(first - present), sorted(m2), sorted(m3))
            if self.panel_last.get((car, name)) != state:
                self.panel_last[(car, name)] = state
                say_log(f"panels {name} car {car} model {model} damage {damage}: of {len(first)} panels removed {state[0]}, mode 2 {state[1]}, mode 3 {state[2]}")

    def on_cop_start(self):
        """A pursuit where the player is the cop: it begins at once (no warning phase, no spotted sequence), the suspect is the AI car."""
        self.cop_over_until = 0.0
        self.on_pursuit_start()
        self.cop_mode = True
        self.spotted_until = 0.0
        self._update_hold()
        self._begin()

    COP_OVER_QUIET = 40.0  # s after a cop pursuit ends in which the game's own end-of-pursuit lines (a level, "census over") start nothing
    COP_OVER_ECHO = 3.0  # s of it in which not even the game's "you are chased" counts
    COP_OPEN_WAIT = 2.5  # s a cop pursuit waits for the game's start cutscene before it opens anyway

    def on_cop_end(self, how):
        """The suspect is busted or wrecked (in custody) or got away (all chasers down, the area left, the escape timer): when he is
        gone it is over, no search and no cooldown."""
        if not self.in_pursuit:
            return
        self.in_pursuit, self.searching = False, False
        self.open_due = 0.0
        self.cop_over_until = now() + self.COP_OVER_QUIET
        self.quiet()
        if how in ("busted", "wrecked"):
            self.say("busted", 5, [Step("self", "arrest"), Step("dispatch", "arrestacknowledge")], prio=P_CRITICAL, age=15, label="suspect in custody")
            self.want_music("busted")
        else:
            self._lost_lines()
            self.want_music("escaped")

    def _begin(self, intro: bool = True) -> bool:
        """The chase proper starts (the game says the suspect is resisting arrest, or the felony level reaches 1): the
        intro and the opening lines. Until then a cop only warns (a traffic stop). True when it began just now."""
        if self.begun or not self.in_pursuit:
            return False
        self.begun = True
        self.next_ambient = now() + 12
        if intro:
            self.want_music("intro")
        if self.cop_mode:
            self.open_due = now() + self.COP_OPEN_WAIT  # the game plays a cutscene as the pursuit starts: it would cut the opening off (tick says it after)
            return True
        self._open_chase()
        return True

    def _open_chase(self) -> None:
        """The opening lines of a chase: the unit's report and dispatch's answer (and the federal takeover when the feds are already in)."""
        opening = "pursuitstartwanted" if self.reported_spot else random.choice(["pursuitstartwanted", "pursuitstartranaway"])
        steps = [Step("self", opening, pre="emergency", tags=("reinit", "reported") if self.reported_spot else ())]
        tier = "pursuitstartacknowledgehigh" if self.heat >= 4 else "pursuitstartacknowledgemed" if self.heat >= 2 else "pursuitstartacknowledge"
        steps.append(Step("dispatch", tier if self.chatter.lib.has("dispatch", tier) else "pursuitstartacknowledge"))
        self.say("start", 5, steps, prio=P_IMPORTANT, age=15, label="pursuit start")
        if self.feds_here and self.heat >= 4:
            self._takeover()

    def on_resisting(self):
        if not self.in_pursuit:
            self.on_pursuit_start()
        self._begin()

    # -- the warning phase: a traffic stop
    def _traffic_stop(self, rammed: bool, model: str | None = None) -> None:
        if model in ("", "0"):
            model = None
        if model is None and len(self.chatter.active) == 1:
            model = self.chatter.active[0]  # one cop is stopping him: it is he who speaks
        self.chatter.ensure_voice(model, ("trafficstopspeeding", "trafficstoprammed"))
        steps = [Step("self", "trafficstoprammed" if rammed else "trafficstopspeeding", "static" if rammed else None, model=model)]
        self.stop_warned, self.stop_fine = now(), False
        if rammed:  # the warning line (speeding) that started a moment ago is the wrong one now: the ram replaces it
            self.chatter.cancel_labels(("traffic stop",))
        if not self.stop_acked:  # dispatch answers the first stop only
            steps.append(Step("dispatch", "dispatchacknowledgerequest"))
        self.say("trafficstop_ram" if rammed else "trafficstop", 12 if rammed else 20, steps, prio=P_EVENT, age=20 if rammed else 10,
                 label="traffic stop (rammed)" if rammed else "traffic stop")

    def on_chaser_warning(self):
        """A cop's siren before the chase: a traffic stop. His lines are the traffic stop ones: the rammed ones when the
        suspect rammed him, the speeding ones in any other case (speeding included)."""
        if not self.in_pursuit or self.begun:
            return
        self._traffic_stop(now() - self.rammed_at < self.RAM_WINDOW)
        self.stop_acked = True

    # -- felony level
    def on_heat(self, n):
        n = int(n)
        if n == 0:
            return
        if not self.in_pursuit and now() < self.cop_over_until:
            return  # (the level the game sets as a cop pursuit ends: it started the intro over the busted music)
        if not self.in_pursuit:
            self.on_pursuit_start()
        old, self.heat = self.heat, n
        self.chatter.heat = n
        self.music.heat = max(1, n)  # (before the transition song is picked: its tier)
        began = self._begin()  # (the music then is the intro)
        if self.intro_at and not began:  # spotted: the intro was waiting for the sequence, the felony level ends the wait
            self.intro_at = 0.0
            if (self.music.pending or self.music.state) == "idle":
                self.want_music("intro")
                return
        if n == old and not began:
            return
        if n > old and n >= 2:
            self._heat_chain(n)
        if began:
            return
        # the music's state counts as what it is about to be: an intro asked for a moment ago (events arrive faster than the
        # music thread takes them) must not be overwritten by the pursuit song
        state = self.music.pending or self.music.state
        if self.searching and n > old:
            self.transition_due = True  # the level rose while he is being looked for (the feds came in): the transition plays when he is found, not the plain heat song
        elif state not in ("intro", "idle") and not self.searching:
            self.want_music("transition")
        elif state == "idle":
            self.want_music("heat")

    def _heat_chain(self, n: int) -> None:
        """A level change: the commander's or dispatch's report (dispatch brings the state units in at 2 to 4). Level 5 and up is the
        federal takeover (if it has not been announced yet), the first time at 3 or 4 the state units' arrival: by a fast car's rule
        or reached in the chase, once per pursuit."""
        if (n >= 5 or (n >= 4 and self.feds_here)) and not self.takeover_said:
            self._takeover()
            return
        if n in (3, 4) and (self.state_rule or not (self.state_said or self.cop_mode)) and not self.takeover_said:
            self.state_rule = False
            self._state_takeover(n)
            return
        self._level_report(n)

    def _level_report(self, n: int) -> None:
        """The report of a new level: dispatch (its "level" lines at 3 and 5, as the others tell of units arriving or of who
        commands), the commander, or the pursuit's own unit; sometimes another unit acknowledges."""
        tags = ("level",) if n in (3, 5) else ()
        who = random.choices([Step("dispatch", f"heat{n}", tags=tags), Step("cross", f"heat{n}", "emergency"), Step("self", f"heat{n}", "emergency")], weights=[1, 1, 1])[0]  # (the units: 1 in 9 before)
        steps = [who]
        if random.random() < 0.4:
            steps.append(Step("other", f"heat{n}acknowledge" if n == 5 else "acknowledgegeneral"))
        self.chatter.cool.pop(f"heat{n}", None)
        self.say(f"heat{n}", 3, steps, prio=P_CRITICAL if n == 5 else P_IMPORTANT, age=15, label=f"heat {n}")

    def _closing(self, n: int, level_said: bool) -> Step:
        """The line that closes a takeover: dispatch (or a unit) announces the new level, or who commands now. `level_said`: the level
        really is n (the feds' level 5), so a level line fits; else only who commands."""
        control = Step("dispatch", f"heat{n}", tags=("control",))
        if not level_said:
            return control
        return random.choices([Step("dispatch", f"heat{n}", tags=("level",)), control, Step(random.choice(["cross", "self"]), f"heat{n}", "emergency")], weights=[4, 3, 2])[0]

    def _state_takeover(self, n: int = 3) -> None:
        """The state units come in at level `n` (3, or 4 against a car close to the feds' speed): dispatch says they are inbound, then
        the level change or who commands."""
        self.state_said = True
        steps = [Step("dispatch", "heat3", tags=("inbound",)), self._closing(3, True) if n == 3 else Step("dispatch", f"heat{n}")]
        self.chatter.cool.pop("heat3", None)
        self.say("heat3", 3, steps, prio=P_CRITICAL, age=15, label="state units")

    def _takeover(self) -> None:
        """The federal takeover: the federal report, the patrol units comply, or argue, are reassured and then comply. Once per
        pursuit: when the feds first come in (felony level 5, or the first interceptor or SWAT truck, from level 1 against a car
        that reaches 195 mph), not again when the level then reaches 5."""
        if self.takeover_said:
            return
        if self.searching:  # the cops have lost him: the feds come in when he is found again
            self.takeover_waits = True
            return
        self.takeover_waits = False
        self.takeover_said = True
        # dispatch says the feds are inbound; only then the federal officer speaks, and the patrol units answer him (no unit argues or
        # confirms before he has spoken); dispatch or a unit then closes with the level or who commands
        steps = [Step("dispatch", "heat5", tags=("inbound",)), Step("fed", "heat5", "emergency")]
        if random.random() < 0.5:
            steps.append(Step("other", "heat5acknowledge"))
        else:
            steps += [Step("other", "heat5argue"), Step("dispatch", "heat5reassure"), Step("other", "heat5acknowledge")]
        steps.append(self._closing(5, self.heat == 5))  # (a jump to 6: who commands, not "level 5")
        self.chatter.cool.pop("heat5", None)
        self.say("heat5", 3, steps, prio=P_CRITICAL, age=15, label="federal takeover")

    # -- units
    def on_unit(self, d: dict):
        """What kind of car a chasing model is (the game's list of police cars): interceptors and SWAT trucks use the federal
        voices, the Corvette and the patrol cars the patrol ones."""
        if d.get("model") and d.get("kind"):
            self.chatter.kinds[d["model"]] = d["kind"]
            if d["kind"] in ("interceptor", "swat"):
                self.feds_here = True
                if self.begun and self.heat >= 4:  # (the feds take over when the level says so: against a fast car they are in the chase from level 1)
                    self._takeover()

    def on_stunt(self, d: dict):
        """The suspect's car jumped or spun (the game's velocity and heading): a unit says it."""
        if not (self.in_pursuit and self.begun) or self.searching:
            return
        kind = d.get("kind")
        if kind == "roll":  # rare and worth a word: it goes before the routine talk (18 of 27 rolls were not said, 2026-12-26)
            self.say("stuntroll", 12, [Step("self", "stuntroll")], prio=P_IMPORTANT, age=12, interrupt=True, label="suspect stunt: roll")
        elif kind == "spin" and now() < self.spikes_spin_until:
            pass  # the spike strip's spin: the units have said it
        elif kind in ("jump", "spin"):
            self.say("stunt" + kind, 12, [Step("self", "stunt" + kind)], prio=P_EVENT, age=10, label="suspect stunt: " + kind)

    def forget(self, key) -> None:
        """A car that is down or dismissed does not speak any more (the voice it had is kept for the line it is saying)."""
        if key in self.chatter.active:
            self.chatter.active.remove(key)

    HEAT_LINES = ("heat ", "federal takeover", "state units")  # the labels of the level and takeover reports
    CROSS_WAIT = 3.0  # s after Cross's car joins before he may speak: the level report that comes with it is enqueued a moment later
    CROSS_WAIT_MAX = 30.0  # s he waits for the level and takeover lines at most

    def _cross_tick(self, t: float) -> None:
        """Cross says who he is when no level or takeover line is queued or being said (their report comes first)."""
        if t < self.cross_due:
            return
        if self.chatter.pending(self.HEAT_LINES) and t < self.cross_due + self.CROSS_WAIT_MAX:
            return
        self.cross_due = 0.0
        if self.in_pursuit and self.begun:
            self.say("cross_in", 5, [Step("cross", "onscene")], prio=P_CROSS, age=15, label="Cross takes over")

    def on_car_joined(self, car, model):
        model = car_key(model, car)
        self.joins += 1
        self.touch(model)
        if model in self.chatter.cross_keys and not self.cross_said and self.begun:  # Cross arrives: he says who he is and that he takes over
            self.cross_said = True
            self.cross_due = now() + self.CROSS_WAIT  # he announces himself once the level and takeover lines are said (_cross_tick)
            return
        if not self.begun and now() - self.started_at > 25:  # the chase has gone on without a level or a "resisting" line
            self._begin()
        if not self.begun or self.searching:
            return  # before the chase only the warning cop speaks; while he is being looked for nobody has eyes on him
        if self.backup_coming is not None and self.joins > self.backup_coming:
            self.backup_coming = None
            self.say("joined", 9, [Step("dispatch", "backuponscene")], prio=P_AMBIENT, label="the backup is on scene")
            return
        if random.random() < 0.6:
            self.say("joined", 9, [Step("self", "responding", model=model)], prio=P_AMBIENT, label="unit responding")
        else:
            self.say("joined", 9, [Step("self", "onscene", model=model, callsign=True)], prio=P_AMBIENT, label="unit on scene")

    def on_takedown(self, car, model):
        """A cop goes in to ram: what he says is what he is about to do, so it is worth saying only at once."""
        model = car_key(model, car)
        self.touch(model)
        if self.begun and not self.searching:
            self.struck_at = now()
            self.say("takedown", 25, [Step("self", "aggressive", model=model, tags=("strike",))], age=3, label="takedown")

    def on_low_hp(self, car, model, damage):
        model = car_key(model, car)
        self.touch(model)
        if self.begun:
            answer = "damaged" if self.chatter.lib.has(self.chatter.unit_voice(self.chatter.resolve(model)), "damaged") else "acknowledgegeneral"  # (a "copy", "10-4")
            asker = "air" if self.heli is not None and self.heli["arrived"] and random.random() < 0.3 else "other"  # "you guys okay down there?"
            self.say("damaged", 180, [Step(asker, "damagedcheckin"), Step("self", answer, model=model)], prio=P_AMBIENT, label="damaged check-in", unit=model)

    def on_cop_wrecked(self, model, car=None):
        model = car_key(model, car)
        self.touch(model)
        t = now()
        self.wrecks.append(t)
        self.wrecked_at[model] = t
        if len([w for w in self.wrecks if t - w < 25]) < 2 and self.chatter.hit_was_wreck(model):
            self._count_down(model, t)
            self.last_burst["wreck"] = t  # (his hit line was still in its static: it goes on as the wreck line)
            self.forget(model)
            return
        self._count_down(model, t)
        self.chatter.cancel_unit(model)  # what it was going to say about being hit is out of date
        if self._burst_ok("wreck"):
            if len([w for w in self.wrecks if t - w < 25]) >= 2:
                steps = [Step("self", "multipleunitsdown", "emergency", model=model), Step("dispatch", "dispatchmultipleunitsdownacknowledge")]
                self.say("wreck", 60, steps, prio=P_CRITICAL, age=25, label="multiple units down", interrupt=True, unit=model)
                self.wrecks.clear()  # those units are counted; the next takedown starts a new count

            else:
                self.say("wreck", 60, [Step("self", "wreck", "static", model=model, under=True)], prio=P_CRITICAL, age=25, label="unit down",
                         interrupt=True, unit=model)
        self.forget(model)

    WIPED_DOWNS, WIPED_WITHIN, WIPED_WAIT = 2, 60.0, 8.0  # so many units down within so many s and one or none left: s until he says so

    def _count_down(self, model, t: float) -> None:
        """A unit is down; when that leaves one or none, the one that is left (or the helicopter) says so once the reports are over."""
        self.downs = [d for d in self.downs if t - d < self.WIPED_WITHIN] + [t]
        if len(self.downs) >= self.WIPED_DOWNS and len([m for m in self.chatter.active if m != model]) <= 1 and not self.cop_mode:
            self.wiped_due = t + self.WIPED_WAIT

    def _wiped_tick(self, t: float) -> None:
        self.wiped_due = 0.0
        units, air = list(self.chatter.active), self.heli is not None and self.heli["arrived"]
        if not self.in_pursuit or not self.begun or self.searching or len(units) > 1 or not (units or air):
            return  # others have come, or nobody is left to say it
        who = Step("air", "requestbackup", tags=("=wiped",)) if air and (not units or random.random() < 0.5) else \
            Step("self", "requestbackup", model=units[0], tags=("=wiped",))
        self.say("wiped", 60, [who], prio=P_IMPORTANT, age=15, label="everyone else is down: backup requested")
        self.downs.clear()
        if self.backup_asked is None:
            self.backup_asked = (t, self.joins)  # (dispatch answers by what the game does)

    def on_dismissed(self, model, car=None):
        model = car_key(model, car)
        self.say("dismiss", 25, [Step("self", "requestdisengage", model=model)], prio=P_AMBIENT, label="unit dropping back")
        self.forget(model)

    # -- collisions
    HIT_COOLDOWN = 60.0  # s between two hit reports of one unit
    COPRAM_GAP = 15.0  # s between two "he hit me" lines of the units (the suspect hit by a cop), whichever unit says them
    RAM_FORCE = 2500.0  # a hit on a cop that is stopping the driver counts as a ram from this force (a scrape of 200 to 1300 does not)
    RAM_WINDOW = 6.0  # s a ram counts for the cop's warning line

    def on_collision(self, d: dict):
        """A collision of the player's car (the game's own callback): with a cop (who hit whom), traffic, a roadblock car."""
        if not self.in_pursuit:
            return
        with_, resp = d.get("with", ""), d.get("resp", "")
        force = float(d.get("force", 0))
        if force >= 3000:
            self.last_hit = now()
        if with_ == "cop" and resp == "player" and self.begun:
            self.cop_hit_t = now()  # (the state line after it tells whether he was at the roadblock)
        # the last state line is up to 1.5 s old, and at 68 m/s that is 100 m: the distance now is that less what he drove since
        if with_ != "roadblock" and d.get("id") in self.rb_cars and not self.rb_resolved:
            with_ = "roadblock"  # a car of the roadblock by its id (the game's own "roadblock" test misses a car that was not kept, or that has become a chaser)
        rb_now = self.rb_last - (self.st or {}).get("speed", 0.0) * (now() - self.rb_last_t) if self.rb_last >= 0 else -1.0
        if with_ == "cop" and resp == "player" and self.begun and not self.rb_resolved and rb_now <= 60 and now() - self.rb_last_t <= 3:
            with_ = "roadblock"  # (the roadblock's cars are chasers too, once he is at them: the game's own test says cop)
        if with_ == "cop":
            if not self.begun:  # a cop who is stopping him
                if resp == "player" and force >= self.RAM_FORCE:
                    self.rammed_at = now()
                    self._traffic_stop(True, car_key(d.get("model"), d.get("id")) if d.get("model") not in ("", "0", None) else None)
                    self.stop_acked = True
            elif resp == "player":
                where = d.get("dir", "")  # which side of the cop was hit (the game's positions), "" when unknown
                model = car_key(d.get("model", ""), d.get("id") if d.get("id") != "0" else None)  # the very cop who was hit
                if model in self.wrecked_at:
                    pass  # a unit that is down does not tell about the hit that did it
                elif self.cop_mode and (self.open_due or now() - self.started_at < 5.0):
                    pass  # the pursuit's opening is still to be said: the suspect's car touching a unit as it starts does not cut it off
                elif now() - self.hit_said.get(model, -1e9) >= self.HIT_COOLDOWN and self._burst_ok("hit"):  # a unit that was hit does not report it again for a while
                    self.hit_said[model] = now()
                    self.say("copsrammed", 6, [Step("self", "rammed", "static", model=model if model not in ("", "0") else None, tags=(where,) if where else ())],
                             prio=P_HIT, age=3, interrupt=True, label="cop rammed by the suspect" + (f" ({where})" if where else ""), unit=model)
            elif self.searching:
                pass  # the cops have lost him: a cop that hit him, or a rhino, is not about
            elif self.chatter.kinds.get(d.get("model", "")) == "rhino":
                self.say("rhinohit", 6, [Step("rhino", "rhinohit")], prio=P_IMPORTANT, age=4, label="rhino hit the suspect")
            else:
                cop = car_key(d["model"], d.get("id") if d.get("id") != "0" else None) if d.get("model") not in ("", "0", None) else None  # the cop who hit him is the one who says it
                if cop not in self.wrecked_at and now() - self.last_copram >= self.COPRAM_GAP and self._burst_ok("hit"):
                    self.last_copram = now()
                    self.say("copram", 8, [Step("self", "rammedenemy", model=cop)], prio=P_HIT, age=3, label="suspect hit by a cop", unit=cop)
        elif self.searching:
            pass  # the cops have lost him: nobody sees him hit traffic, a roadblock or the world
        elif with_ == "traffic" and self.begun and resp == "player":
            self.say("hittraffic", 10, [Step("self", "hittraffic")], prio=P_EVENT, age=6, label="suspect hit traffic")
        elif with_ == "roadblock" and self.begun:
            self._roadblock_result(True)
        elif with_ == "world" and self.begun and force >= 20000:
            self.say("crash", 15, [Step("self", "enemycrashed", tags=("crash",))], prio=P_AMBIENT, age=10, label="suspect crashed")

    # -- roadblocks
    def on_roadblock_try(self):
        """The game has tried to build a roadblock (the line comes after the result: the cars or "no roadblock"): a unit asks
        for one and dispatch approves or denies it by what the game did."""
        outcome, self.rb_outcome = self.rb_outcome, None
        self.chatter.cancel_labels(("roadblock requested, approved", "roadblock requested, denied"))  # built (or not) now: an answer still waiting is moot
        if outcome is not None:
            self._roadblock_exchange(outcome)  # (the game has said so before, with "roadblock outlook": then this is a repeat, held off)

    def on_roadblock_outlook(self, word):
        """The game has rolled for the next roadblock and will build it in a few seconds (or not): the unit asks for one now, and
        dispatch approves or denies it by what the game is about to do."""
        self._roadblock_exchange(word == "approved")
        self.spikes_planned = False

    # -- spike strips (the Felony Rework lays one at some of the roadblocks from felony level 4 up)
    def on_spikes_planned(self):
        """Said just before "roadblock outlook approved": the roadblock that is coming has a strip."""
        self.spikes_planned = True

    def on_spikes_laid(self, side):
        self.rb_spikes = side

    # s the report may wait: the federal takeover, which nothing cuts, was being announced at the first strip he hit (2026-12-28). Over 55 of them in
    # the log (8 to 38 s, 23 as a rule) a report is heard in 89% of the cases with 25 s, 25% with the 6 s of the other roadblock results.
    SPIKES_AGE = 25.0

    def on_spikes_hit(self):
        """He drove over the strip and spins: a unit or the helicopter calls the hit, and now and then another one sees him spin out."""
        self.spikes_spin_until = now() + 8
        up = self.heli is not None and self.heli["arrived"]
        first = [Step("air" if up and random.random() < 0.4 else "self", "ptspikestriphit", "static", under=True)]
        if random.random() < 0.5:
            first.append(Step("other", "stuntspin", within=6.0))
        self._spikes_result(first, None, (), "spikes hit", age=self.SPIKES_AGE)

    def on_spikes_missed(self):
        self._spikes_result([], "roadblockmissed", ("=spikes",), "spikes missed")

    def on_emp(self, result, car, model):
        """A unit's EMP on the suspect: the unit that fired tells of a miss; a hit has no recordings, a unit sees him lose control."""
        if not (self.in_pursuit and self.begun):
            return
        key = car_key(model, car)
        if result == "hit":
            self.spikes_spin_until = now() + 5
            self.say("emp", 0, [Step("self", "stuntspin", "static", model=key, under=True)], prio=P_HIT, age=5, interrupt=True,
                     label="EMP hit")
        else:
            self.say("emp", 0, [Step("self", "ptempmissed", model=key)], prio=P_HIT, age=5, label="EMP missed")

    def _spikes_result(self, first: list, action: str | None, tags: tuple, label: str, age: float = 6) -> None:
        self.rb_spikes, self.rb_resolved = "", True  # this is the result of the roadblock too
        if not (self.in_pursuit and self.begun):
            return
        self.chatter.cancel_labels((*self.ROADBLOCK_BEFORE, "roadblock missed"), stop_now=True)
        who = random.choice(["self", "dispatch"])
        self.say("rbresult", 0, [*first, *([Step(who, action, tags=tags)] if action else [])], prio=P_HIT, age=age, interrupt=True, label=label)

    def _insist(self, tag: str, steps: list) -> None:
        """After a refusal the unit that asked insists ("I need that roadblock started ASAP"): now and then; Cross always."""
        if self.cross_here:
            steps.append(Step("cross", "denybackupacknowledge", tags=("=" + tag,)))
        elif random.random() < 0.5:
            steps.append(Step("self", "denybackupacknowledge", tags=("=" + tag,)))

    def _roadblock_exchange(self, outcome: bool) -> None:
        if not (self.in_pursuit and self.begun) or self.searching or self.heat < 3:
            return
        if not self.chatter.ready("rbrequest", 40):
            return
        answer = "dispatchacknowledgerequest" if outcome else "dispatchdenyrequest"
        # the request is a roadblock line of a unit, or a request for one from the unit's help-request lines
        asking = Step("self", "requestbackup", tags=("=roadblock",)) if random.random() < 0.4 else Step("self", "roadblockdeployed", tags=("=request",))
        if self.spikes_planned:
            asking = Step("self", "requestbackup", tags=("=spikes", "roadblock")) if random.random() < 0.5 else Step("self", "roadblockdeployed", tags=("=spikes", "=request"))
        steps = [asking, Step("dispatch", answer)]
        if not outcome:  # Cross, when he is in the chase, answers the refusal himself
            self._insist("roadblock", steps)
        self.chatter.enqueue(steps, P_IMPORTANT, 10, "roadblock requested, " + ("approved" if outcome else "denied"))
        if outcome:
            self._expect("roadblock")

    def on_roadblock_layout(self):
        self.rb_none, self.rb_spikes = False, ""
        self.rb_gap = "left"  # both right cars: the opening is on the left

    def on_roadblock_layout_all(self):
        self.rb_none, self.rb_spikes = False, ""
        self.rb_gap = "middle"

    def on_roadblock_none(self):
        self.rb_outcome, self.rb_gap, self.rb_none = False, "", True

    def on_roadblock(self):
        if not self.in_pursuit:
            return
        if self.rb_none:  # the game prints "spawned" after a roll of no roadblock too: there is nothing to warn about
            self.rb_none = False
            return
        self.rb_outcome = True
        if self.followup and self.followup[0] == "roadblock":
            self.followup = None  # it is built: nobody asks where it is
        self.rb_waiting, self.rb_announced, self.rb_resolved, self.rb_min = True, False, False, 1e9
        self.rb_last, self.rb_last_t = -1.0, 0.0
        if not (self.st and self.st.get("rb", -1) >= 0):  # no distance in the log: said at once
            self._announce_roadblock()

    RB_WARN = 14.0  # s before he reaches a roadblock that its warning is said
    RB_STEP = 1.5  # s between two state lines

    def _announce_roadblock(self) -> None:
        if self.rb_announced:
            return
        self.rb_announced, self.rb_waiting = True, False
        tags = (self.rb_gap,) if self.rb_gap else ()
        if random.random() < 0.5:  # (the units that chase say he is approaching it)
            tags = ("approach",)
        if self.rb_spikes:  # where the strip is matters more than where the gap is
            tags = ("=spikes", self.rb_spikes, "approach")
        self.rb_gap = ""
        self.say("roadblock", 20, [Step(random.choice(["self", "dispatch"]), "roadblockdeployed", tags=tags)], prio=P_HIT, age=8, label="roadblock ahead")

    ROADBLOCK_BEFORE = ("roadblock ahead", "roadblock requested, approved", "roadblock requested, denied")

    def on_roadblock_passed(self):
        """The game saw him get past the roadblock (at once; the state line would tell it up to 3 s later)."""
        if self.in_pursuit and self.begun and not self.rb_resolved:
            self._roadblock_result(now() - self.cop_hit_t <= 2.5)

    def _roadblock_result(self, hit: bool) -> None:
        if self.rb_resolved or (self.rb_spikes and not hit):  # (a strip that is still out says itself whether he missed it)
            return
        self.rb_resolved = True
        self.rb_cars.clear()  # (a car's id is its address: a stale one could be a new car's)
        self.chatter.cancel_labels(self.ROADBLOCK_BEFORE, stop_now=True)  # (no warning of a roadblock that is behind him)
        who = random.choice(["self", "dispatch"])
        if hit:
            self.say("rbresult", 10, [Step(who, "roadblockhit")], prio=P_HIT, age=6, interrupt=True, label="roadblock hit")
        else:
            self.say("rbresult", 10, [Step(who, "roadblockmissed")], prio=P_HIT, age=6, interrupt=True, label="roadblock missed")

    def on_roadblock_car(self, car, model):
        self.rb_cars.add(car)
        say_log("roadblock car", model, "@", car)

    def on_roadblock_gone(self):
        self.rb_waiting = False

    # -- the suspect's car coming apart
    DAMAGE_STEPS = ((0.2, "minor"), (0.45, "major"), (0.75, "major"))
    PART_TAGS = (("bumper", "parts"), ("bumper", "parts"), ("bumper", "parts"), ("fender", "parts"), ("fender", "parts"), ("parts",), ("parts",),
                 ("hood", "parts"), ("trunk", "parts"), ("door", "parts"))  # weighted: the game gives no part, bumpers go first

    GENERIC_MIN_GAIN = 0.06  # damage a state reading (1.5 s) must add for a unit to say how bad it looks: less is a scrape
    GENERIC_GAP = 25.0  # s between two of those reports
    MAJOR_FROM = 0.45  # damage from which the report is a "major" one

    def _damage_step(self, before: float, after: float, t: float):
        """The suspect's car takes damage. Right after a hard hit that passes a step a part has come off (the game tells nothing of which: no
        callback for a panel detaching exists in its Lua) when the panel state is not there to say it; otherwise a unit reports how bad it looks, by
        chance: the harder the hit the likelier, never for a scrape. The lines are the suspect-crashed ones of the voices, picked by their tag
        (tools/tag_lines.py)."""
        crossed = [kind for step, kind in self.DAMAGE_STEPS if before < step <= after]
        if not self.begun or self.searching:
            return
        if t - self.last_hit < 2.5 and t - self.panel_live_at < 10:
            return  # the panel state says which part is hanging or gone (on_panels): no guess
        if crossed and t - self.last_hit < 2.5:
            self.say("damage", 8, [Step("self", "enemycrashed", tags=random.choice(self.PART_TAGS))], prio=P_AMBIENT, age=15,
                     label="part off the suspect's car")
            return
        gain = after - before
        if gain < self.GENERIC_MIN_GAIN or t - self.last_generic_damage < self.GENERIC_GAP or random.random() >= min(0.9, 0.2 + 2 * gain):
            return
        self.last_generic_damage = t
        self.say("damage", 8, [Step("self", "enemycrashed", tags=("major" if after >= self.MAJOR_FROM else "minor",))], prio=P_AMBIENT, age=15,
                 label="suspect's damage reported")

    # -- state of the pursuit
    BRAKE_DECEL = 3.5  # m/s per s of slowing down that counts as the suspect on the brakes (the game logs no pedal, so the speed tells)
    BRAKE_HOLD = 2.5  # s of that slowing down before a unit says so
    BRAKE_MIN_SPEED = 11.0  # m/s (the state line's speed is metres per second) the suspect was doing when he started

    def _brake_step(self, speed, dmg_before, dmg_now, t, chasers):
        """Brakes pressed = speed falling fast; held for BRAKE_HOLD seconds (a crash, which drops the speed with damage, is not it)."""
        prev = getattr(self, "_brake_prev", None)
        self._brake_prev = (t, speed)
        if prev is None or t - prev[0] > 5:
            self.brake_since = None
            return
        dt = max(t - prev[0], 0.1)
        braking = chasers and self.begun and prev[1] >= self.BRAKE_MIN_SPEED and (prev[1] - speed) / dt >= self.BRAKE_DECEL and dmg_now - dmg_before < 0.05
        if not braking:
            self.brake_since = None
            return
        say_log(f"brake check: {prev[1]:.1f} -> {speed:.1f} m/s over {dt:.1f} s")
        self.brake_since = getattr(self, "brake_since", None) or prev[0]
        if t - self.brake_since >= self.BRAKE_HOLD:
            self.brake_since = None
            heli = (AIR_KEY,) if self.heli is not None and self.heli["arrived"] else ()  # (the helicopter has brake lines too)
            near, action = self.chatter.brake_speaker(self.st.get("near"), heli)
            if near is None:
                return  # none of the units in the chase has a brake line
            self.touch(near)
            self.say("brake", 45, [Step("self", action, model=near, tags=("=brake",))], prio=P_EVENT, age=4, label="suspect on the brakes")

    def on_state(self, d: dict):
        """The pursuit's status line (every 1.5 s): a cutscene, a roadblock coming and passed, a stop, cops close or far."""
        t = now()
        speed, nearest, chasers = float(d.get("speed", 0)), float(d.get("nearest", -1)), int(d.get("chasers", 0))
        before = self.st.get("damage", 0.0) if self.st else 0.0
        self.st = {"t": t, "speed": speed, "damage": float(d.get("damage", 0)), "chasers": chasers, "nearest": nearest,
                   "near": car_key(d["nearmodel"], d["near"]) if d.get("near", "0") != "0" and d.get("nearmodel", "0") != "0" else None,
                   "heading": float(d.get("heading", 0)), "rb": float(d.get("rb", -1))}
        if int(d.get("cut", 0)):
            self.cut_until = t + 2.0
        if not self.in_pursuit:
            return
        self._damage_step(before, self.st["damage"], t)
        self.slow_since = (self.slow_since or t) if (speed < 8 and chasers) else None
        self._brake_step(speed, before, self.st["damage"], t, chasers)
        if self.stop_fine and speed >= 14:  # driving away: he is not pulling over
            self.chatter.cancel_labels(("driver pulling over",))
            self.stop_fine = False
        if not self.begun and not self.stop_fine and self.stop_warned and 2 < t - self.stop_warned < 30 and self.slow_since and t - self.slow_since >= 1.5:
            self.stop_fine = True  # the warned driver slows down: the cop reports it
            self.say("fine", 10, [Step("self", "fine")], prio=P_EVENT, age=8, label="driver pulling over")
        rb = self.st["rb"]
        if rb >= 0:
            # "heading into a roadblock" is said by how long it is before he gets there, not by how far it is: a car at 50 m/s that is told at
            # 260 m has 5 s, less than the line takes
            if self.rb_waiting and rb / max(speed, 8.0) <= self.RB_WARN:
                self._announce_roadblock()
            if not self.rb_resolved and rb <= 25 and t - self.cop_hit_t <= 2.5:
                self._roadblock_result(True)  # he hit a cop right at it
            if not self.rb_resolved:
                self.rb_min = min(self.rb_min, rb)
                if self.rb_min < max(50.0, speed * self.RB_STEP) and rb > self.rb_min + 15:  # past it without a collision
                    self._roadblock_result(False)
            self.rb_last, self.rb_last_t = rb, t
        elif self.rb_last >= 0:
            # the roadblock's cars are gone from the state line (they join the chase once he is past, or it is cleared away): near, he passed it
            # (the line is every 1.5 s, so "near" is as far as he goes in two lines); far, it was taken down
            if not self.rb_resolved and self.rb_last <= max(60.0, speed * 2 * self.RB_STEP):
                self._roadblock_result(False)
            self.rb_last = -1.0
        if speed < 2.5 and chasers and self.begun:  # stopped with cops about
            self.stopped_since = self.stopped_since or t
            if t - self.stopped_since > 3 and not self.stop_said:
                self.stop_said = True
                action = "bullhorn/arrest" if random.random() < 0.5 else "busting"
                horn = self.st.get("near") if action.startswith("bullhorn") else None  # (the cop who is nearest has the loudspeaker)
                self.touch(horn)
                self.say("stopped", 15, [Step("self", action, model=horn)], prio=P_BULLHORN if horn else P_EVENT, label="suspect stopped", unit=horn)
        elif speed >= 6:
            if self.stop_said and self.begun and not self.searching:  # got away from the cops closing in
                self.say("bustevaded", 20, [Step("self", "bustevaded")], prio=P_EVENT, age=6, label="suspect evaded the bust")
            self.stopped_since, self.stop_said = None, False
        if self.begun and not self.searching:
            if 0 <= nearest < 25:
                self.near_since = self.near_since or t
                if t - self.near_since > 4 and (chasers >= 2 or random.random() < 0.25):  # (the plain lines tell the others which side to take: with two cops or more)
                    action = "bullhorn/closetoenemy" if chasers < 2 or random.random() < 0.25 else "closetoenemy"
                    near = self.st["near"]  # the cop who is close is the one who says it (bullhorn included)
                    self.touch(near)
                    self.say("close", 25, [Step("self", action, model=near)], prio=P_BULLHORN if action.startswith("bullhorn") else P_EVENT, age=4,
                             label="cop close to the suspect", unit=near if action.startswith("bullhorn") else None)  # (a bullhorn warning goes before the hit lines)
            else:
                self.near_since = None
            if nearest > 150:
                self.far_since = self.far_since or t
            else:
                if self.far_since and t - self.far_since > 6 and 0 <= nearest < 80:
                    self.say("regained", 30, [Step("self", "foundenemy", "emergency", callsign=False)], prio=P_IMPORTANT, label="suspect found again")
                self.far_since = None

    # -- losing the cops
    def on_escaping_started(self):
        if not self.in_pursuit or self.searching:
            return
        self.searching = True
        self.chatter.cancel_labels(self.FOUND_TALK)  # he is being lost again: a queued "found him" is out of date
        delay = self.LOSING_DELAY if now() - self.found_at > self.FOUND_HOLDS else self.LOSING_DELAY_AGAIN
        self.losing_at, self.losing_said = now() + delay, False  # (said when the search lasts: see _losing_tick)
        self.cooldown_music_at = now() + self.COOLDOWN_MUSIC_DELAY  # (the search flaps on and off: the song changes only when it lasts)

    def _air_tags(self) -> tuple:
        """With the helicopter up, half of the "I have lost him" lines may be the ones that ask it ("fast air, you still got your eye on him?")."""
        return ("air",) if self.heli is not None and self.heli["arrived"] and random.random() < 0.5 else ()

    COOLDOWN_MUSIC_DELAY = 4.0  # s he has to be lost before the cooldown song comes
    # found a moment ago, he has to be gone for longer: 2026-12-27 the units lost and found him five times in 26 s
    LOSING_DELAY_AGAIN, FOUND_HOLDS = 8.0, 25.0
    LOSING_DELAY = 3.0  # s he has to be lost before a unit says so (the search flaps on and off for a second or two)

    def _losing_tick(self, t: float) -> None:
        if self.losing_at and t >= self.losing_at:
            self.losing_at = 0.0
            if self.in_pursuit and self.searching:
                self.losing_said = True
                self.say("losing", self.SEARCH_GAP, [Step("self", "losing", tags=self._air_tags()), Step("dispatch", "dispbreakaway", "emergency")],
                         prio=P_IMPORTANT, label="losing the suspect")
                self.next_losing_update = t + random.uniform(18, 30)

    def on_escaping_stopped(self):
        if not self.searching:
            return
        self.searching = False
        self.cooldown_music_at = 0.0
        said, self.losing_said, self.losing_at = self.losing_said, False, 0.0
        if self.in_pursuit:
            # dispatch's search talk (the perimeter, the updates) is out of date: it stops, and the unit says he found him
            self.chatter.cancel_labels(self.SEARCH_TALK, stop_now=True)  # (cut at once: search talk over a found suspect)
            if self.takeover_waits:
                self._takeover()
            if said:  # (a search that did not last was never said: nobody says he is found)
                self.found_at = now()
                self.say("regained", self.SEARCH_GAP, [Step("self", "foundenemy", "emergency")], prio=P_IMPORTANT, label="suspect found again")
            self.want_music("transition" if self.transition_due else "heat")
            self.transition_due = False

    def _set_repair(self, pending: bool) -> None:
        self.repair_pending = pending
        if hasattr(self, "music"):
            self.music.loop_low = pending  # the cooldown song goes round until the repair (or whatever ends it)

    SEARCH_GAP = 3.0  # s: the least time between two "losing him" or two "found him again" lines (the search flaps on and off)
    LOST_TALK = ("suspect lost",)  # the "he is gone" lines: out of date once he is spotted again
    FOUND_TALK = ("suspect found again",)  # the "found him" lines: out of date once he is being searched for again
    SEARCH_TALK = ("losing the suspect", "losing update")  # dispatch's talk while the suspect is being looked for

    def on_reported_spot(self):
        """A patrol cop has spotted a reported vehicle (a crime report, or a car that escaped and was not repaired): the
        chase starts at once, and the cop says he found a wanted suspect, not that he is stopping a driver."""
        self.chatter.cancel_labels(self.SEARCH_TALK + self.LOST_TALK, stop_now=True)  # the search is over: found
        if not self.in_pursuit:
            self.on_pursuit_start()
        self.reported_spot = True
        if self._begin(intro=False):
            # the spotted sequence runs first, as in any chase: the intro comes when it is over (or at the first felony level)
            self.intro_at = self.spotted_until

    REPORT_CALLS = {"HIT AND RUN": "dispatchcallhitandrun"}  # the crime a driver reported -> dispatch's call for it (the others: speeding)

    def on_crime_reported(self, level, reason):
        """Someone reported the player ("CRIME REPORTED: ..."): dispatch calls it out and a unit takes the call. (From here the patrols are the
        cars of felony level `level`: crimewatch.lua.) The next free roam talk waits: another made-up call right after would confuse."""
        if self.in_pursuit:
            return
        call = self.REPORT_CALLS.get(reason.strip().upper(), "dispatchcallspeeding")
        steps = [Step("dispatch", call, "emergency"), Step("self", "callresponding"), Step("dispatch", "dispatchacknowledgerequest")]
        self.next_idle = max(self.next_idle, now() + 60)
        self.chatter.enqueue(steps, prio=P_IMPORTANT, max_age=20, label="crime reported")

    def on_repair_needed(self):
        """The game says the escape was in a damaged car (it printed this just before the escape): until the car is repaired
        the suspect is not fully lost."""
        self._set_repair(True)

    def on_busting_started(self):
        """The game's "busted in 5 seconds" countdown: a unit orders the driver out over his loudspeaker or reports that he is
        stopped."""
        if not self.in_pursuit:
            return
        self.stop_said = True  # the state line's "suspect stopped" would say the same
        action = "bullhorn/arrest" if random.random() < 0.5 else "busting"
        horn = (self.st or {}).get("near") if action.startswith("bullhorn") else None
        self.touch(horn)
        self.say("busting", 8, [Step("self", action, model=horn)], prio=P_BULLHORN if horn else P_IMPORTANT, age=4, label="busted in a few seconds",
                 unit=horn)
        if self.music.has("busting"):  # a theme with a busting song (Most Wanted's) plays it while the countdown runs
            self.want_music("busting")

    def on_busting_stopped(self):
        pass  # the busting song plays out, then the heat songs go on (Music.go keeps anything else from cutting it)

    SPOTTED_SECONDS = 6.0  # the slow-motion sequence that opens a chase (the game does not report it as a cutscene)

    def _update_hold(self) -> None:
        """Talk below critical priority waits while a cutscene runs or the opening sequence of a chase is on."""
        want = self.in_cutscene or now() < self.spotted_until
        if want != self.chatter.hold:
            self.chatter.set_hold(want)

    def on_cutscene_on(self):
        """The game says a cutscene started: nothing is said, what is queued waits."""
        self.cut_events = True
        self.in_cutscene = True
        self._update_hold()

    def on_cutscene_off(self):
        self.in_cutscene = False
        if self.open_due:
            self.open_due = max(self.open_due, now() + 0.6)  # the cop pursuit's opening, once the picture is back
        self._update_hold()

    def on_fine_paid(self):
        """The fine of a traffic stop was paid (the game prints it just before its "escaped" prompt): the stop is over, nobody
        was lost: no lines and no cooldown music."""
        self.fine_paid = True

    def on_escaped(self):
        self.in_pursuit, self.searching = False, False
        self.quiet()
        if self.fine_paid:
            self.fine_paid = False
            self._set_repair(False)
            self.want_music("idle")
            return
        if self.repair_pending:  # still reported: the cooldown music goes on and dispatch keeps up the search updates
            self.escaped = False
            self.next_losing_update = now() + random.uniform(18, 30)
            self.want_music("cooldown_low")
            return
        self.escaped = False  # nothing to repair: this is the full escape, so its music plays now (not the cooldown song to its end)
        self._lost_lines()
        self.want_music("escaped")

    def _lost_lines(self):
        self.say("lost", 5, [Step(random.choice(["self", "dispatch"]), "lost"), Step("dispatch", "lostacknowledge")], prio=P_CRITICAL, age=15, label="suspect lost")

    def on_repaired(self):
        """The car was repaired (or swapped) after an escape: fully escaped."""
        if not self.repair_pending:
            return
        self._set_repair(False)
        self.escaped = False
        self._lost_lines()
        self.want_music("escaped")

    def on_repair_cancelled(self):
        """A cop spotted the car again: a new pursuit (its start resets the rest)."""
        self._set_repair(False)
        self.chatter.cancel_labels(self.SEARCH_TALK + self.LOST_TALK)

    def on_repair_ended(self):
        """The car was left for a mission: the escape neither completes nor is undone; the music stops."""
        if not self.repair_pending:
            return
        self._set_repair(False)
        if self.music.state in ("cooldown_low", "cooldown_high"):  # (NFS Heat's repair wait plays cooldown_high)
            self.want_music("idle")

    # -- the end
    def _arrested(self, label: str) -> None:
        self.in_pursuit, self.searching = False, False
        self.quiet()
        self.say("busted", 5, [Step("self", "arrest"), Step("dispatch", "arrestacknowledge")], prio=P_CRITICAL, age=15, label=label)
        self.want_music("busted")

    def on_busted(self):
        self._arrested("suspect arrested")

    def on_player_wrecked(self):
        self._arrested("suspect stopped")

    def on_pursuit_over(self):
        was = self.in_pursuit
        self.in_pursuit, self.searching = False, False
        self.heat = 0
        if was:  # over without escape, bust or wreck: treated as an escape
            self.quiet()
            if self.music.state in ("intro", "heat", "transition", "cooldown_high"):
                self.want_music("cooldown_low")
            self.escaped = True

    # -- the helicopter: not a unit of the game, a voice (the "air" profile) that comes now and then at felony level 3 and up
    def _heli_cfg(self, key: str, default: float) -> float:
        return float(self.cfg.get(key, default))

    def _heli_tick(self, t: float) -> None:
        if self.heli is not None:
            self._heli_run(t)
            return
        if self.heat < 3 or self.heat in self.heli_used or self.searching:
            return
        if self.heli_next_roll == 0.0:
            self.heli_next_roll = t + self._heli_cfg("heli_roll_seconds", 120)
            return
        if t < self.heli_next_roll:
            return
        self.heli_next_roll = t + self._heli_cfg("heli_roll_seconds", 120)
        if random.random() < self._heli_cfg("heli_chance", 1 / 3):
            self._heli_spawn(t)
        elif random.random() < self._heli_cfg("heli_denial_voiced", 0.3):  # a refusal is not said at every roll
            steps = [Step("self", "requestbackup", tags=("=air",)), Step("dispatch", "denybackup")]
            self.chatter.enqueue(steps, P_AMBIENT, 10, "air support requested, denied")

    def _heli_spawn(self, t: float) -> None:
        """Dispatch approves the request, then the helicopter comes: it stays 2 to 3 minutes (5 to 6 from felony level 5), says its
        lines, and goes. Whether it has a midair collision (it stays) or goes down (it leaves, and does not come back at this level) is
        decided now, for about the middle of its stay."""
        level = self.heat
        stay = random.uniform(300, 360) if level >= 5 else random.uniform(120, 180)
        arrive = t + 14  # the request and the answer first
        mid = arrive + stay * random.uniform(0.45, 0.55)
        down = random.random() < self._heli_cfg("heli_down", 0.003)
        collide = (not down) and random.random() < self._heli_cfg("heli_collide", 0.015)
        self.heli = {"arrive": arrive, "until": arrive + stay, "arrived": False, "warned": False, "next_talk": 0.0,
                     "down_at": mid if down else None, "collide_at": mid if collide else None}
        self.heli_used.add(level)
        say_log(f"air support approved: stays {stay:.0f} s" + (", will go down" if down else "") + (", midair collision" if collide else ""))
        steps = [Step("self", "requestbackup", tags=("=air",)), Step("dispatch", "backupontheway", tags=("=air",))]
        self.chatter.enqueue(steps, P_IMPORTANT, 10, "air support requested, approved")

    def _heli_run(self, t: float) -> None:
        h = self.heli
        if not h["arrived"]:
            if t >= h["arrive"]:
                h["arrived"] = True
                self.chatter.air_on = True
                self.chatter.enqueue([Step("air", "initialize")], P_IMPORTANT, 12, "helicopter on station")
            return
        if h["down_at"] is not None and t >= h["down_at"]:
            self.heli = None  # gone down: its level is used up
            self.chatter.air_on = False
            self.chatter.enqueue([Step("air", "wreck")], P_IMPORTANT, 12, "helicopter going down")
            return
        if h["collide_at"] is not None and t >= h["collide_at"]:
            h["collide_at"] = None
            self.chatter.enqueue([Step("air", "hit", tags=("=minor",))], P_IMPORTANT, 12, "helicopter midair collision")
        if not h["warned"] and t >= h["until"] - 25:
            h["warned"] = True
            self.chatter.enqueue([Step("air", "lowonfuel")], P_AMBIENT, 15, "helicopter low on fuel")
        if t >= h["until"]:
            self.heli = None
            self.chatter.air_on = False
            self.chatter.enqueue([Step("air", "disengaging")], P_AMBIENT, 15, "helicopter disengaging")
            return

    def on_cross_armed(self, model):
        """The game is about to put Cross in a Corvette ZR1 into the chase: that model speaks with his voice from now on."""
        self.chatter.cross_models.add(str(model))

    def on_cross_here(self, car=None):
        self.cross_here = True
        if car:  # the game says which car he is: he alone has his voice
            self.chatter.cross_keys = {car_key(m, car) for m in self.chatter.cross_models}
            self.chatter.cross_models.clear()

    def on_cross_gone(self):
        self.cross_here = False
        self.chatter.cross_models.clear()
        self.chatter.cross_keys.clear()

    def on_state_rule(self):
        """The game raised the felony level to 3 or 4 for a fast car (the level change follows)."""
        self.state_rule = True

    def on_garage_in(self):
        """The player drives into a garage (the Felony Rework prints it): it counts as an escape. A pending repair is completed by
        the game (it prints "repaired"); in the search the suspect is treated as lost at once; the cooldown songs stay off while
        he is inside, and the escaped song plays instead."""
        self.in_garage = True
        if self.repair_pending:
            return  # "repaired" follows
        if self.in_pursuit and self.searching:
            self.in_pursuit, self.searching, self.escaped = False, False, False
            self.quiet()
            self._lost_lines()
            self.want_music("escaped")
        else:
            self.on_garage_enter()

    def on_garage_out(self):
        """Out of the garage: if the escape is still not complete (the car was not repaired) the cooldown songs come back."""
        self.in_garage = False
        self.resume_cooldown_at = now() + 3.0  # a repair that completes the escape comes a moment after the exit: no song then

    def on_garage_enter(self):
        if self.repair_pending:  # the repair (or leaving the car) says when the escape is complete
            return
        if self.escaped or self.music.state == "cooldown_low":
            self.escaped = False
            self.want_music("escaped")
        else:
            self.want_music("idle")

    # -- time-driven talk
    def tick(self, game_running: bool) -> None:
        t = now()
        if self.chatter.hold and t - self.chatter.hold_since > 90:  # a cutscene does not last this long: its end was missed
            self.in_cutscene, self.spotted_until = False, 0.0
            self.chatter.set_hold(False)
        elif self.chatter.hold and not self.in_cutscene and t >= self.spotted_until:
            self._update_hold()
        if self.wiped_due and t >= self.wiped_due:
            self._wiped_tick(t)
        if self.loose_wait:
            self._loose_tick(t)
        if self.cross_due:
            self._cross_tick(t)
        if self.open_due and not self.in_cutscene and t >= self.open_due:  # a cop pursuit's opening, after the game's start cutscene
            self.open_due = 0.0
            if self.in_pursuit:
                self._open_chase()
        if self.backup_asked and t - self.backup_asked[0] > 6:  # dispatch answers by what the game did
            _, joins = self.backup_asked
            self.backup_asked = None
            if self.in_pursuit:
                reply = "backupontheway" if self.joins > joins else "denybackup"
                steps = [Step("dispatch", reply)]
                if reply == "denybackup":
                    self._insist("backup", steps)
                else:
                    self.backup_coming = self.joins
                    self._expect("units")
                self.say("backupreply", 10, steps, prio=P_AMBIENT, age=20, label="backup " + ("approved" if reply == "backupontheway" else "denied"))
        if self.intro_at and t >= self.intro_at:
            self.intro_at = 0.0
            if self.in_pursuit and (self.music.pending or self.music.state) == "idle":
                self.want_music("intro")
        if self.in_pursuit and self.begun:
            self._heli_tick(t)
        self._followup_tick(t)
        self._panel_retry()
        self._losing_tick(t)
        if self.cooldown_music_at and t >= self.cooldown_music_at:
            self.cooldown_music_at = 0.0
            if self.in_pursuit and self.searching:
                self.want_music("cooldown_high")
        if self.resume_cooldown_at and t >= self.resume_cooldown_at:
            self.resume_cooldown_at = 0.0
            if self.repair_pending and not self.in_pursuit and not self.in_garage:
                self.want_music("cooldown_low")
        if self.in_pursuit and self.begun and not self.jam_end_said and t >= self.chatter.jam_until:
            self.jam_end_said = True
            self.chatter.enqueue([Step("dispatch", "dispatchjammerend")], P_BULLHORN, 20, "comms back")
        if (self.in_pursuit and self.searching or self.repair_pending and not self.in_pursuit) and t >= self.next_losing_update:
            self.next_losing_update = t + random.uniform(14, 26)  # (was 20 to 35) the updates while he is lost or the car waits for its repair
            self.say("losingupdate", 15, [Step("dispatch", "losingupdate")], prio=P_AMBIENT, label="losing update")
        if self.in_pursuit and self.begun and not self.searching and t >= self.next_ambient \
                and not self.chatter.queue and not self.chatter.busy:
            lo, hi = self.cfg["pursuit_chatter_seconds"]
            self.next_ambient = t + random.uniform(lo, hi) * (0.75 if self.heat >= 4 else 1.0)
            self._ambient()
        if not self.in_pursuit and not self.repair_pending and self.in_world and game_running and t >= self.next_idle and t >= self.quiet_until \
                and not self.chatter.queue and not self.chatter.busy:
            self.next_idle = t + random.uniform(*self.cfg["idle_chatter_seconds"])
            self._idle()

    def _move_in_tags(self, t: float) -> tuple:
        """What a unit that moves in may say: "again" only soon after one of them went for the suspect, a ram or a PIT now and then."""
        if t - self.struck_at < self.AGAIN_WITHIN and random.random() < 0.5:
            return ("=again",)
        return ("strike",) if random.random() < 0.3 else ()

    AGAIN_WITHIN = 45.0  # s
    RHINOS_FROM = 4  # the felony level the Raptor, the heavy unit, comes from: units ask for "rhinos" (10-44) from there

    def _ambient(self) -> None:
        """Talk that fits the moment, every few seconds of a pursuit: what the cops would say about how it is going. Replies
        are chains (a prompt and its answer); nothing answers by itself."""
        st, t = self.st, now()
        if not st or t - st["t"] > 6:
            return
        near, far = 0 <= st["nearest"] < 40, st["nearest"] > 120
        pool = [(1, "amb_onscene", 30, [Step("self", "onscene", callsign=True)], "unit on scene")]
        if near:
            pool += [
                (3, "amb_close", 30, [Step("self", "closetoenemy" if st["chasers"] >= 2 else "bullhorn/closetoenemy", model=st.get("near"))], "cop close to the suspect"),
                (3, "amb_aggr", 40, [Step("self", "aggressive", tags=self._move_in_tags(t)), Step("other", "acknowledgegeneral")], "cops move in"),
                (2, "amb_pass", 40, [Step("self", "aggressive", tags=("=fallback",)) if random.random() < 0.35 else Step("self", "passive"),
                                     Step("other", "acknowledgegeneral")], "cops hold back"),
            ]
        if far:
            if self.backup_asked is None:
                pool += [(3, "amb_backup", 45, [Step("self", "requestbackup", tags=("alone",) if len(self.chatter.active) == 1 else ())], "backup requested")]
        if st["speed"] > 40 or st["damage"] > 0.4:
            pool += [(3, "amb_sitrep", 45, [Step("dispatch", "requestsitrep"), Step("self", "sitrep")], "situation report")]
        if self.heat >= 3 and t - self.started_at > 45 and self.jam_end_said and random.random() < 0.04 and self.chatter.cool.get("jam", 0) <= t:
            self.chatter.cool["jam"] = t + 300  # a few seconds of jammed comms: every unit plays static
            self.chatter.jam_until, self.jam_end_said = t + random.uniform(8, 15), False
            self.chatter.jam_open = True
            say_log("comms jammed")
            return
        if self.heli is not None and self.heli["arrived"]:  # the helicopter talks as the units do: its lines are in the pool, with their weights
            word = random.choices(["spottedenemy", "foundenemy", "identify", "badweather"], weights=[4, 2, 1, 0.5])[0]
            pool += [(3, "amb_air", 25, [Step("air", word)], "helicopter talk"),
                     (2, "amb_air_sitrep", 45, [Step("dispatch", "requestsitrep"), Step("air", "sitrep")], "air situation report")]
            if near:
                pool += [(2, "amb_air_aggr", 40, [Step("air", "aggressive"), Step("other", "acknowledgegeneral")], "the helicopter goes on")]
        if self.heat == 4 and not self.feds_here and not self.takeover_said:  # the feds take an interest before they come (level 5)
            pool += [(2, "amb_fed_checkin", 150, [Step("fed", "damagedcheckin"), Step("self", "sitrep")], "federal check-in")]
        if t - self.started_at > 60 and self.heat >= 3:
            pool += [(1, "amb_pull", 90, [Step("self", "requestdisengage"), Step(random.choice(["other", "other", "other", "cross"]), "donotdisengage")],
                      "cop asks to drop back")]  # another unit tells him not to fall back; Cross now and then
        ready = [p for p in pool if self.chatter.cool.get(p[1], 0) <= t and self.chatter.can(p[3])]
        if not ready:
            return
        w, key, cool, steps, label = random.choices(ready, weights=[p[0] for p in ready])[0]
        if key == "amb_backup":
            # dispatch answers at once by what the game is about to do: it fills the chase up to its maximum of ten cars, so there is
            # room (the backup comes) unless the chase is full
            room = st["chasers"] < BACKUP_MAX_CHASERS
            rhino = ("=rhino",) if self.heat >= self.RHINOS_FROM and random.random() < 0.35 else ()
            steps = [Step("self", "requestbackup", tags=rhino), Step("dispatch", "backupontheway", tags=rhino) if room else Step("dispatch", "denybackup")]
            if room:
                self.backup_coming = self.joins
                self._expect("units")
            else:
                self._insist("backup", steps)
            label = "backup requested, " + ("approved" if room else "denied")
        self.say(key, cool * self.cfg["ambient_cooldown_scale"], steps, prio=P_AMBIENT, age=AMBIENT_AGE, label=label)

    def _idle(self) -> None:
        r = random.random()
        if now() >= self.next_dispatch_idle and r < 0.5:  # one clip holds a cop and dispatch talking: rare
            self.next_dispatch_idle = now() + random.uniform(*self.cfg["dispatch_idle_seconds"])
            steps = [Step("dispatch", "dispatchidletalk")]
        elif r < IDLE_TALK_SHARE:
            steps = [Step("dispatch", "idletalk")]
        else:
            call = random.choice(["dispatchcallspeeding", "dispatchcallhitandrun", "dispatchcallstreetracing", "dispatchcalldamagetoproperty"])
            if random.random() < 0.25:  # a unit wants more on the call and dispatch has no description yet
                steps = [Step("dispatch", call, "emergency"), Step("self", "callrequestdescription"), Step("dispatch", "dispatchcallunknowndescription")]
            else:
                steps = [Step("dispatch", call, "emergency"), Step("self", "callresponding"), Step("dispatch", "dispatchacknowledgerequest")]
        self.chatter.enqueue(steps, prio=P_IDLE, max_age=20, label="free roam")


# --- running ----------------------------------------------------------------------------------------------------


def game_running() -> bool:
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Driver.exe", "/NH"], capture_output=True, text=True, timeout=5).stdout
        return "Driver.exe" in out
    except Exception:
        return True


def follow(path: Path):
    """Yield the lines written to the log from now on (None while there is nothing new).

    The file is read as bytes with real offsets: in text mode `tell()` is an opaque cookie that is huge when a read stops
    between a CRLF's two characters (the game writing a line), which looked like the log shrinking and replayed the whole
    session. A line is yielded only once its newline has arrived. A log that really shrinks (a new game) is read again from
    the start."""
    f = None
    pos = 0
    pending = b""
    while True:
        try:
            size = path.stat().st_size
        except OSError:
            nap(1)
            continue
        if f is None:
            f = open(path, "rb")
            pos = size  # at start: only what is written from now on
            f.seek(pos)
        elif size < pos:
            say_log(f"the log shrank from {pos} to {size} bytes: read again from the start")
            f.close()
            f = open(path, "rb")
            pos, pending = 0, b""
        chunk = f.read(1 << 16)
        if not chunk:
            nap(0.1)
            yield None
            continue
        pos += len(chunk)
        *lines, pending = (pending + chunk).split(b"\n")
        for raw in lines:
            yield raw.rstrip(b"\r").decode("utf-8", "replace")


def as_list(value) -> list:
    return [] if not value else value if isinstance(value, list) else [value]


MUSIC_CATEGORIES = ("intro", "heat", "transition", "cooldown", "busted", "escaped")


# The music sets the player chooses between when the scanner starts: key -> (name, does this theme folder belong to it).
MUSIC_SETS = {
    "undercover": ("NFS Undercover", lambda name: name.lower().startswith("uctheme")),
    "mostwanted": ("NFS Most Wanted", lambda name: "most wanted" in name.lower()),
    "rivals": ("NFS Rivals", lambda name: name.lower().startswith("rivals")),
    "heatday": ("NFS Heat (day)", lambda name: "heatday" in name.lower()),
    "heatnight": ("NFS Heat (night)", lambda name: "heatnight" in name.lower()),
}


# The folders of the music sets: each a folder of themes, or a theme folder itself. "music_root" (a folder, or a list of them, of
# themes of either game: the game is told by the theme's name) is still read.
# NFS Heat's folder holds both of its sets (HeatDay, HeatNight; nfsheatday, nfsheatnight in the Unit Vehicles download): their names tell them apart.
MUSIC_KEYS = {
    "undercover": "music_root_undercover",
    "mostwanted": "music_root_mostwanted",
    "rivals": "music_root_rivals",
    "heat": "music_root_heat",
}


def find_themes(cfg: dict) -> dict[str, tuple[Path, str | None]]:
    """name -> (folder, music set or None) of every pursuit music theme in the music folders, minus the blacklisted ones."""
    blocked = set(cfg.get("theme_blacklist", []))
    found: dict[str, tuple[Path, str | None]] = {}

    def scan(root, music_set):
        root = Path(root)
        subs = [root] if is_theme_dir(root) else [s for s in sorted(root.iterdir()) if s.is_dir() and is_theme_dir(s)] if root.is_dir() else []
        for sub in subs:
            if sub.name not in blocked:
                named = next((k for k, (_, belongs) in MUSIC_SETS.items() if belongs(sub.name)), None)
                found.setdefault(sub.name, (sub, music_set if music_set in MUSIC_SETS else named))

    for music_set, key in MUSIC_KEYS.items():
        for root in as_list(cfg.get(key)):
            scan(root, music_set)
    for root in as_list(cfg.get("music_root")):
        scan(root, None)
    return found


def available_music_sets(cfg: dict) -> list[str]:
    sets = {s for _, s in find_themes(cfg).values()}
    return [key for key in MUSIC_SETS if key in sets]


def _choose(title: str, question: str, options: list[tuple[str, str]], default: str) -> str:
    """A small window with one radio button per (value, label) of `options` and a Start button; `default` when there is no
    window (no tkinter, no display) or it is closed."""
    try:
        import tkinter
        root = tkinter.Tk()
    except Exception:
        return default
    answer = default
    root.title(title)
    root.attributes("-topmost", True)
    root.resizable(False, False)
    pick = tkinter.StringVar(value=default)
    tkinter.Label(root, text=question, padx=24, pady=12).pack()
    for value, label in options:
        tkinter.Radiobutton(root, text=label, variable=pick, value=value, padx=24, anchor="w").pack(fill="x")

    def done():
        nonlocal answer
        answer = pick.get()
        root.destroy()

    tkinter.Button(root, text="Start", width=12, command=done).pack(pady=12)
    root.protocol("WM_DELETE_WINDOW", done)
    root.bind("<Return>", lambda _e: done())
    root.update_idletasks()
    root.geometry(f"+{(root.winfo_screenwidth() - root.winfo_width()) // 2}+{(root.winfo_screenheight() - root.winfo_height()) // 3}")
    root.mainloop()
    return answer


def _remember(config_path: str, key: str, value) -> None:
    """Keep a start-up answer in the config file as the next start's default."""
    config = Path(config_path)
    try:
        saved = json.loads(config.read_text(encoding="utf-8")) if config.exists() else {}
        saved[key] = value
        config.write_text(json.dumps(saved, indent=2, ensure_ascii=False) + chr(10), encoding="utf-8")
    except (OSError, ValueError) as error:
        say_log("could not save", key, "to", config_path, "-", error)


def ask_music_set(config_path: str, cfg: dict, chosen: str | None = None) -> dict:
    """At every start: a window asks which music to play, NFS Undercover's, NFS Most Wanted's (the sets whose themes are there)
    or none ("off"). `chosen` (--music) answers without a window. The answer is kept as the next default (music_set_last)."""
    available = available_music_sets(cfg)
    if chosen is None:
        if not available:  # no themes: nothing to ask
            cfg["music_set"] = None
            return cfg
        last = cfg.get("music_set_last")
        default = last if last in (*available, "off") else "undercover" if "undercover" in available else available[0]
        options = [(key, MUSIC_SETS[key][0]) for key in available] + [("off", "No music")]
        chosen = _choose("Pursuit music", "Which pursuit music do you want?", options, default)
        _remember(config_path, "music_set_last", chosen)
    cfg["music"] = chosen != "off"
    cfg["music_set"] = chosen if chosen in available else None
    if not cfg["music"]:
        say_log("music: off")
    return cfg


def ask_chatter(config_path: str, cfg: dict, chosen: str | None = None) -> dict:
    """At every start, after the music: a window asks whether to play the police radio chatter. `chosen` (--chatter on/off)
    answers without a window. The answer is kept as the next default (chatter_last)."""
    if chosen is None:
        last = cfg.get("chatter_last")
        default = last if last in ("on", "off") else "on" if cfg.get("chatter", True) else "off"
        chosen = _choose("Police radio", "Do you want the police radio chatter?", [("on", "Chatter"), ("off", "No chatter")], default)
        _remember(config_path, "chatter_last", chosen)
    cfg["chatter"] = chosen == "on"
    if not cfg["chatter"]:
        say_log("chatter: off")
    return cfg


def ask_game_duck(config_path: str, cfg: dict, chosen: str | None = None) -> dict:
    """At every start, after the chatter: a window asks whether the game's sound dips while a line is spoken (GameDuck). Not asked
    without the chatter (no lines) or without pycaw (requirements.txt). `chosen` (--duck-game on/off) answers without a window. The
    answer is kept as the next default (duck_game_last)."""
    if not cfg.get("chatter", True):
        cfg["duck_game"] = False
        return cfg
    if not GameDuck.available():
        if chosen == "on" or cfg.get("duck_game"):
            say_log("game sound dip: needs pycaw (pip install -r requirements.txt); off")
        cfg["duck_game"] = False
        return cfg
    if chosen is None:
        last = cfg.get("duck_game_last")
        default = last if last in ("on", "off") else "on" if cfg.get("duck_game") else "off"
        level = round(100 * float(cfg.get("duck_game_volume", 0.6)))
        chosen = _choose(
            "Game sound under the radio",
            f"Turn the game's sound (engines, effects) down to {level}% while the police radio talks?",
            [("on", "Turn it down"), ("off", "Leave it as it is")],
            default,
        )
        _remember(config_path, "duck_game_last", chosen)
    cfg["duck_game"] = chosen == "on"
    return cfg


def is_theme_dir(path: Path) -> bool:
    """A Unit Vehicles pursuit-music theme folder: it holds the heat folder itself (the other parts are optional: NFS Heat's
    themes have no intro and no cooldown)."""
    return path.is_dir() and (path / "heat").is_dir()


def load_config(path: str) -> dict:
    config = Path(path)
    saved = json.loads(config.read_text(encoding="utf-8")) if config.exists() else {}
    return {**DEFAULTS, **saved}


# --- asking where things are --------------------------------------------------------------------------------------------

def _chatter_ok(path: str) -> bool:
    """The folder that holds the voice folders: dispatch and the cop profiles (cop1, cop2 ...)."""
    p = Path(path)
    if not p.is_dir():
        return False
    names = {c.name.lower() for c in p.iterdir() if c.is_dir()}
    return "dispatch" in names and any(re.fullmatch(r"cop\d+", n) for n in names)


def _themes_inside(path: str) -> bool:
    """The folder that holds the theme folders (uctheme1 ..., MWTheme1 ...)."""
    p = Path(path)
    return p.is_dir() and any(is_theme_dir(c) for c in p.iterdir() if c.is_dir())


def setup_paths(config_path: str, cfg: dict, force: bool = False) -> dict:
    """Open a file or folder window for each thing the scanner needs that the config does not name (or that is not there): the
    game's Driver.log, the folder of the radio lines, the pursuit music. What is chosen is saved in the config file."""
    needs = [
        ("log", "Driver.log", lambda v: bool(v) and Path(v).is_file(),
         "Select the game's Driver.log (it is in the Driver San Francisco folder, next to Driver.exe; it appears once the game has run)."),
        ("chatter_root", "the radio chatter folder", lambda v: bool(v) and _chatter_ok(v),
         "Select the chatter folder: the folder that holds all the voice folders, dispatch, cop1, cop2 ... (and cross, fed1, air ...), as in the Unit Vehicles addon's sound/chatter2/<voice set>."),
    ]
    music = [
        ("music_root_undercover", "NFS Undercover",
         "Select the NFS Undercover music folder: the folder that holds the theme folders uctheme1, uctheme2 ... (the Unit Vehicles addon's sound/uvpursuitmusic). Cancel if you do not have it."),
        ("music_root_mostwanted", "NFS Most Wanted",
         "Select the NFS Most Wanted music folder: the folder that holds the theme folders MWTheme1, MWTheme2 ... Cancel if you do not have it."),
        ("music_root_rivals", "NFS Rivals",
         "Select the NFS Rivals music folder: the folder that holds the theme folder Rivals (the Unit Vehicles NFS Rivals theme's sound/uvpursuitmusic). Cancel if you do not have it."),
        ("music_root_heat", "NFS Heat",
         "Select the NFS Heat music folder: the folder that holds the theme folders HeatDay and HeatNight (nfsheatday and nfsheatnight as the Unit Vehicles NFS Heat theme comes: its sound/uvpursuitmusic). Cancel if you do not have it."),
    ]
    have_music = bool(find_themes(cfg))
    # a music folder is asked for when it was never answered (an empty answer is a skip) and, without --setup, nothing else supplies music
    ask_music = [m for m in music if force or (m[0] not in cfg and not (have_music and not force))]
    todo = [n for n in needs if force or not n[2](cfg.get(n[0]))]
    if not todo and not ask_music:
        return cfg
    try:
        import tkinter
        from tkinter import filedialog, messagebox
    except ImportError:
        sys.exit("The scanner needs to know where " + ", ".join(n[1] for n in todo) + " are: set " + ", ".join(n[0] for n in todo + music) + " in " + config_path)
    root = tkinter.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        for step, (key, what, ok, message) in enumerate(todo, 1):
            current = as_list(cfg.get(key))
            start = str(Path(current[0]).parent) if current and Path(current[0]).parent.exists() else os.path.expanduser("~")
            messagebox.showinfo(f"Scanner setup {step} of {len(todo)}", message, parent=root)
            if key == "log":
                chosen = filedialog.askopenfilename(parent=root, title="Select Driver.log", initialdir=start,
                                                    filetypes=[("Driver.log", "*.log"), ("All files", "*.*")])
                cfg[key] = chosen
            elif key == "chatter_root":
                cfg[key] = filedialog.askdirectory(parent=root, title="Select the radio chatter folder", initialdir=start, mustexist=True)
            if not ok(cfg.get(key)):
                messagebox.showerror("Scanner setup", f"No usable {what} was chosen. Run the scanner again to choose it.", parent=root)
                sys.exit(f"{what} not set")
        for key, game, message in ask_music:
            current = as_list(cfg.get(key))
            start = str(Path(current[0]).parent) if current and Path(current[0]).parent.exists() else os.path.expanduser("~")
            messagebox.showinfo("Scanner setup: music", message, parent=root)
            folder = filedialog.askdirectory(parent=root, title=f"Select the {game} pursuit music folder", initialdir=start, mustexist=True)
            cfg[key] = folder if folder and _themes_inside(folder) else ""  # "" = skipped (not asked again)
            if folder and not cfg[key]:
                hint = " Choose the folder that holds the theme folders, not a theme folder itself." if is_theme_dir(Path(folder)) else ""
                messagebox.showwarning("Scanner setup", f"No theme folders (each with intro and heat folders in it, like uctheme1 or MWTheme1) were found in {folder}: {game} is skipped.{hint}", parent=root)
        if not any(cfg.get(k) for _, k in MUSIC_KEYS.items()) and not find_themes(cfg):
            messagebox.showinfo("Scanner setup", "No pursuit music folder was chosen: the scanner plays the chatter only. Run it with --setup to choose one later.", parent=root)
    finally:
        root.destroy()
    saved = json.loads(Path(config_path).read_text(encoding="utf-8")) if Path(config_path).exists() else {}
    for key, *_ in needs:
        saved[key] = cfg[key]
    for key, *_ in ask_music:
        saved[key] = cfg[key]
    Path(config_path).write_text(json.dumps(saved, indent=2, ensure_ascii=False) + chr(10), encoding="utf-8")
    say_log("setup saved to", config_path)
    return cfg


def main() -> None:
    global SPEED, DRY
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(Path(__file__).with_name("config.json")))
    ap.add_argument("--dry-run", action="store_true", help="print what would play, no sound")
    ap.add_argument("--replay", help="feed this log file instead of following the live one")
    ap.add_argument("--speed", type=float, default=1.0, help="clock factor for --replay")
    ap.add_argument("--setup", action="store_true", help="choose the Driver.log, the chatter folder and the music folder again")
    ap.add_argument("--no-gui", action="store_true", help="never open the file selection windows (the paths are in the config)")
    ap.add_argument("--music", choices=[*sorted(MUSIC_SETS), "off"], help="play this game's music, or none (no question asked at the start)")
    ap.add_argument("--chatter", choices=["on", "off"], help="play the police radio chatter or not (no question asked at the start)")
    ap.add_argument("--duck-game", choices=["on", "off"], help="turn the game's sound down while a line is spoken, or not (no question asked)")
    args = ap.parse_args()
    cfg = load_config(args.config)
    SPEED, DRY = args.speed, args.dry_run
    if not (args.dry_run or args.replay or args.no_gui):
        cfg = setup_paths(args.config, cfg, force=args.setup)
    if args.music or not (args.dry_run or args.replay or args.no_gui):
        cfg = ask_music_set(args.config, cfg, args.music)
    if args.chatter or not (args.dry_run or args.replay or args.no_gui):
        cfg = ask_chatter(args.config, cfg, args.chatter)
    if args.duck_game or not (args.dry_run or args.replay or args.no_gui):
        cfg = ask_game_duck(args.config, cfg, args.duck_game)
    garage = [re.compile(p) for p in cfg.get("garage_patterns", [])]
    blocked = load_blocked(cfg, Path(args.config).resolve().parent)
    lib = Library(cfg["chatter_root"], blocked, load_tags(cfg, Path(args.config).resolve().parent))
    audio = Audio(cfg)
    music = Music(cfg, audio)
    if cfg.get("music", True):
        music.warm_decoder()
    chatter = Chatter(cfg, lib, audio, music)
    if not args.dry_run and cfg.get("chatter", True):
        base = Path(args.config).resolve().parent
        chatter.said_log = SaidLog(base / "logs", base / cfg.get("lines_index", "lines_index.jsonl"))
        say_log("said log:", chatter.said_log.path)
    atexit.register(lambda: setattr(chatter, "air_on", False))  # (the helicopter is off the flag file when the scanner stops)
    director = Director(cfg, chatter, music)
    threading.Thread(target=chatter.run, daemon=True).start()
    if cfg.get("duck_game") and not (args.dry_run or args.replay):
        duck = GameDuck(float(cfg.get("duck_game_volume", 0.6)), lambda: music.duck)
        duck.start()
        atexit.register(duck.close)
        say_log(f"game sound: down to {duck.level:.0%} while a line is spoken")

    def music_loop():
        while True:
            music.tick()
            time.sleep(0.03)

    threading.Thread(target=music_loop, daemon=True).start()
    say_log("scanner ready;", len(lib.profiles("cop")), "cop voices (widest coverage:", ",".join(c[3:] for c in chatter.wide) + "),", len(music.themes), "pursuit themes,", len(blocked), "lines blocked")
    running, checked = True, 0.0
    source = (l.rstrip("\r\n") for l in open(args.replay, encoding="utf-8", errors="replace")) if args.replay else follow(Path(cfg["log"]))
    for line in source:
        if args.replay:
            if line.startswith("#wait "):  # replay pacing: "#wait N" lets N seconds of game time pass
                end = now() + float(line.split()[1])
                while now() < end:
                    director.tick(True)
                    nap(0.1)
                continue
            time.sleep(0.02)
        if not args.replay and not args.dry_run and now() - checked > 10:
            checked, running = now(), game_running()
        director.tick(running or bool(args.replay))
        if line is None:
            continue
        ev = parse(line, garage)
        if ev:
            say_log("event:", ev[0], *(ev[1] if ev[0] not in ("state", "collision", "unit", "stunt") else (ev[1][0],)))
            director.handle(*ev)
    if args.replay:
        nap(30)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
