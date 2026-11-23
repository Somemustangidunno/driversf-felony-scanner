#!/usr/bin/env python3
"""dsf-scanner: police-scanner chatter and pursuit music for Driver San Francisco.

It follows Driver.log (the mod's Lua scripts and the game's own scripts print what happens), turns lines into
events, and plays radio chatter (Unit Vehicles' recorded lines) and pursuit music over the game's sound.

    python scanner.py                       # follow the live log
    python scanner.py --dry-run --replay LOG --speed 20     # no sound: print what would play for a recorded log

Chatter follows Unit Vehicles' sh_chatter.lua (one line at a time, radio key-up and key-off around each line, static or
an emergency tone before some lines, the same follow-up chains) with these changes: a unit keeps its voice for the whole
pursuit, lines are dropped when they are too old to matter, no line repeats until a good number of others have played,
important lines clear the queue of idle talk, and a pursuit that ends cancels what was queued for it.
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import random
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

AUDIO = (".mp3", ".wav")
SPEED = 1.0  # --speed: replay clock factor (dry runs)
DRY = False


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
    (re.compile(r"Presence set to Trying To Lose The Cops"), "pursuit_start"),
    (re.compile(r"GETAWAY CONSIDERED RESISTING ARREST"), "resisting"),
    (re.compile(r"CHASER WARNING\s*$"), "chaser_warning"),
    (re.compile(r"getawaysettings changed to Heat(\d)"), "heat"),
    (re.compile(r"Chaser joined: model (\d+)"), "chaser_joined"),
    (re.compile(r"MODEL ID: (\d+) TAKING DOWN"), "takedown"),
    (re.compile(r"MODEL ID: (\d+) DAMAGE LEVEL: ([\d.]+) FOLLOWING AT LOW HP"), "low_hp"),
    (re.compile(r"\[Scanner\] cop_wrecked model=(\d+)"), "cop_wrecked"),
    (re.compile(r"Cop dismissed: model (\d+)"), "dismissed"),
    (re.compile(r"FELONY ROADBLOCK SPAWNED"), "roadblock"),
    (re.compile(r"REMOVED ROADBLOCK CAR"), "roadblock_gone"),
    (re.compile(r"\[Scanner\] state heat=(\S+) speed=(-?[\d.]+) damage=(-?[\d.]+) chasers=(\d+) nearest=(-?\d+) heading=(-?[\d.]+)"), "state"),
    (re.compile(r"HEAT TABLE SEARCHING SET TO TRUE"), "searching_start"),
    (re.compile(r"HEAT TABLE SEARCHING SET TO FALSE"), "searching_stop"),
    (re.compile(r"SHOW ESCAPED PROMPT"), "escaped"),
    (re.compile(r"SAVE GAME called at: .*got busted"), "busted"),
    (re.compile(r"SAVE GAME called at: .*got wrecked"), "player_wrecked"),
    (re.compile(r"Pursuit census \(over\)"), "pursuit_over"),
]


def parse(line: str, garage: list) -> tuple[str, tuple] | None:
    for rx, name in PATTERNS:
        m = rx.search(line)
        if m:
            return name, m.groups()
    for rx in garage:
        if rx.search(line):
            return "garage_enter", ()
    return None


# --- the chatter library -----------------------------------------------------------------------------------------


class Library:
    """Files of chatter_root/<profile>/<action>/, listed once; a file is not picked again until 60 others were."""

    def __init__(self, root: str):
        self.root = Path(root)
        self.cache: dict[str, list[Path]] = {}
        self.recent: collections.deque = collections.deque(maxlen=60)

    def files(self, profile: str, action: str) -> list[Path]:
        key = f"{profile}/{action}"
        if key not in self.cache:
            d = self.root / profile / action
            try:
                self.cache[key] = sorted(p for p in d.iterdir() if p.suffix.lower() in AUDIO)
            except OSError:
                self.cache[key] = []
        return self.cache[key]

    def has(self, profile: str, action: str) -> bool:
        return bool(self.files(profile, action))

    def pick(self, profile: str, action: str) -> Path | None:
        files = self.files(profile, action)
        if not files:
            return None
        fresh = [f for f in files if f not in self.recent] or files
        f = random.choice(fresh)
        self.recent.append(f)
        return f

    def profiles(self, prefix: str) -> list[str]:
        try:
            return sorted(p.name for p in self.root.iterdir() if p.is_dir() and re.fullmatch(prefix + r"\d+", p.name))
        except OSError:
            return []


# --- audio ----------------------------------------------------------------------------------------------------------


class Audio:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        if not DRY:
            import pygame

            self.pg = pygame
            pygame.mixer.pre_init(44100, -16, 2, 1024)
            pygame.mixer.init()
            pygame.mixer.set_num_channels(4)
            self.voice = pygame.mixer.Channel(0)
            os.environ.setdefault("SDL_VIDEODRIVER", "dummy")  # the event queue wants the video system; no window opens
            pygame.display.init()
            self.music_end = pygame.USEREVENT + 1
            pygame.mixer.music.set_endevent(self.music_end)
        self.chatter_busy = False

    def play_voice(self, path: Path) -> None:
        """Play one chatter clip and wait for it to finish."""
        say_log("   >>", "/".join(path.parts[-3:]))
        if DRY:
            nap(1.6)
            return
        try:
            snd = self.pg.mixer.Sound(str(path))
        except Exception as e:  # unreadable file: skip it
            say_log("cannot play", path, e)
            return
        snd.set_volume(self.cfg["chatter_volume"])
        self.voice.play(snd)
        while self.voice.get_busy():
            time.sleep(0.02)


# --- music ----------------------------------------------------------------------------------------------------------


class Music:
    """The pursuit music of a Unit Vehicles theme folder: intro, heat, transition, cooldown (high / low), busted, escaped.

    intro -> heat (shuffled songs, one after another); a level change plays a transition then goes on with heat;
    cooldown high while the cops are losing you; cooldown low after the pursuit until it ends; busted and escaped play
    once. The volume drops while a chatter line plays."""

    FOLDERS = {
        "intro": "intro/default",
        "heat": "heat/default",
        "transition": "transition/default",
        "cooldown_high": "cooldown/default/high",
        "cooldown_low": "cooldown/default/low",
        "busted": "busted/default",
        "escaped": "escaped/default",
    }
    LOOPING = ("heat", "cooldown_high")
    NEXT = {"intro": "heat", "transition": "heat", "cooldown_low": "idle", "busted": "idle", "escaped": "idle"}

    def __init__(self, cfg: dict, audio: Audio):
        self.cfg, self.audio = cfg, audio
        self.root = Path(cfg["music_root"])
        blocked = set(cfg.get("theme_blacklist", []))
        self.themes = sorted(p.name for p in self.root.iterdir() if p.is_dir() and p.name not in blocked) if self.root.is_dir() else []
        self.theme: str | None = None
        self.state = "idle"
        self.pending: str | None = None
        self.recent: collections.deque = collections.deque(maxlen=6)
        self.duck = False
        self.level = 1.0
        self.lock = threading.Lock()
        self.current_end = 0.0  # dry run: when the fake song ends
        self.queued: tuple[str, Path] | None = None  # (state, song) the audio engine starts when the current song ends
        self.started_at = 0.0
        self.sent_volume = -1.0

    def choose_theme(self) -> None:
        want = self.cfg.get("theme", "random")
        self.theme = want if want in self.themes else (random.choice(self.themes) if self.themes else None)
        say_log("music theme:", self.theme)

    def songs(self, state: str) -> list[Path]:
        if not self.theme:
            return []
        d = self.root / self.theme / self.FOLDERS[state]
        try:
            return sorted(p for p in d.iterdir() if p.suffix.lower() in AUDIO)
        except OSError:
            return []

    def go(self, state: str) -> None:
        with self.lock:
            self.pending = state

    def _start(self, state: str) -> None:
        self.state = state
        if state == "idle":
            self._stop()
            return
        songs = self.songs(state)
        if not songs:
            say_log("music: no songs for", state)
            self.state = "idle"
            return
        fresh = [s for s in songs if s not in self.recent] or songs
        song = random.choice(fresh)
        self.recent.append(song)
        say_log("music:", state, "-", song.name)
        if DRY:
            self.current_end = now() + 25
            return
        pg = self.audio.pg
        pg.mixer.music.load(str(song))
        self.sent_volume = self.cfg["music_volume"] * self.level
        pg.mixer.music.set_volume(self.sent_volume)
        pg.mixer.music.play()
        self.started_at = now()
        self._queue_next(state, song)

    def _next_for(self, state: str, current: Path | None) -> tuple[str, Path] | None:
        """The state and song that follow `state`'s: its own shuffle again for the looping states, the next state's first
        song otherwise (intro and transition go on with heat), nothing after a song that plays once."""
        nxt = state if state in self.LOOPING else self.NEXT.get(state, "idle")
        if nxt == "idle":
            return None
        songs = self.songs(nxt)
        fresh = [x for x in songs if x not in self.recent and x != current] or [x for x in songs if x != current] or songs
        return (nxt, random.choice(fresh)) if fresh else None

    def _queue_next(self, state: str, current: Path | None) -> None:
        """Hand the next song to the audio engine now, so it starts the moment this one ends: no pause between songs (the
        scanner used to notice the end and then load the next song: a poll and a load of silence)."""
        self.queued = self._next_for(state, current)
        if self.queued is not None and not DRY:
            self.audio.pg.mixer.music.queue(str(self.queued[1]))

    def _on_song_end(self) -> None:
        """The audio engine finished a song (MUSIC_END): the queued one is playing now."""
        if self.queued is None:
            return
        state, song = self.queued
        self.state = state
        self.recent.append(song)
        say_log("music:", state, "-", song.name, "(queued)")
        self._queue_next(state, song)

    def _stop(self) -> None:
        self.queued = None
        if not DRY:
            self.audio.pg.mixer.music.fadeout(600)
        self.current_end = 0.0

    def _playing(self) -> bool:
        if DRY:
            return now() < self.current_end
        return self.audio.pg.mixer.music.get_busy()

    def tick(self) -> None:
        with self.lock:
            want, self.pending = self.pending, None
        if want is not None:
            if self.state != "idle" and not DRY:
                self._fade_out()
            self._start(want)
        elif not DRY and self._ended():
            self._on_song_end()
        elif self.state != "idle" and not self._playing():
            nxt = self.state if self.state in self.LOOPING else self.NEXT.get(self.state, "idle")
            self._start(nxt)
        target = self.cfg["duck_volume"] if self.duck else 1.0
        self.level += max(-0.04, min(0.04, target - self.level))
        if not DRY and self.state != "idle":
            volume = self.cfg["music_volume"] * self.level
            if abs(volume - self.sent_volume) > 0.004:  # not every tick: a volume change takes the audio lock
                self.sent_volume = volume
                self.audio.pg.mixer.music.set_volume(volume)

    def _ended(self) -> bool:
        """True when a song finished on its own and the queued one took over (MUSIC_END, ignored just after a start of our
        own: stopping the old song posts one too)."""
        pg = self.audio.pg
        got = pg.event.get(self.audio.music_end)
        return bool(got) and now() - self.started_at > 0.5 and self.queued is not None and pg.mixer.music.get_busy()

    def _fade_out(self) -> None:
        pg = self.audio.pg
        for i in range(10, 0, -1):
            pg.mixer.music.set_volume(self.cfg["music_volume"] * self.level * i / 10)
            time.sleep(0.04)
        pg.mixer.music.stop()


# --- the chatter director --------------------------------------------------------------------------------------------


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


class Step:
    """One radio transmission: who (voice), the folder (action) and what plays before the line (pre)."""

    def __init__(self, voice: str, action: str, pre: str | None = None, model: str | None = None):
        self.voice, self.action, self.pre, self.model = voice, action, pre, model


class Chatter:
    """Queue of sequences of transmissions. A sequence plays whole, one transmission at a time, in the order given."""

    def __init__(self, cfg: dict, lib: Library, audio: Audio, music: Music):
        self.cfg, self.lib, self.audio, self.music = cfg, lib, audio, music
        self.queue: list[dict] = []
        self.cv = threading.Condition()
        self.cool: dict[str, float] = {}
        self.units: dict[str, str] = {}  # model id -> its voice profile, kept for the pursuit
        self.active: list[str] = []  # model ids seen in the pursuit
        self.cops = lib.profiles("cop")
        self.feds = lib.profiles("fed")
        self.last_voice = ""
        self.busy = False  # a sequence is being played (or its gap is running)
        self.generation = 0  # raised when a pursuit ends: older queued lines are dropped

    # -- voices
    def unit_voice(self, model: str | None) -> str:
        if model is None and self.active:
            model = random.choice(self.active)
        if model is None:
            return random.choice(self.cops) if self.cops else "dispatch"
        if model not in self.units:
            taken = set(self.units.values())
            free = [c for c in self.cops if c not in taken] or self.cops
            self.units[model] = random.choice(free)
        return self.units[model]

    def other_voice(self, model: str | None) -> str:
        mine = self.unit_voice(model) if model else None
        pool = [self.unit_voice(m) for m in self.active if self.unit_voice(m) != mine] or [c for c in self.cops if c != mine]
        return random.choice(pool) if pool else (mine or "dispatch")

    def voices(self, step: Step) -> list[str]:
        v = step.voice
        if v == "self":
            return [self.unit_voice(step.model)]
        if v == "other":
            return [self.other_voice(step.model)]
        if v == "cross":
            return ["cross", "dispatch"]
        if v == "fed":
            return [random.choice(self.feds), "cross"] if self.feds else ["cross"]
        return [v]

    # -- queue
    def ready(self, key: str, seconds: float) -> bool:
        if now() < self.cool.get(key, 0):
            return False
        self.cool[key] = now() + seconds
        return True

    def enqueue(self, steps: list[Step], prio: int = 2, max_age: float = 10.0, label: str = "") -> None:
        if not self.cfg.get("chatter", True):
            return
        with self.cv:
            if prio >= 3:  # important lines clear idle and routine talk that has not started
                self.queue = [q for q in self.queue if q["prio"] >= prio]
            if len(self.queue) >= 4:
                lowest = min(self.queue, key=lambda q: q["prio"])
                if lowest["prio"] >= prio:
                    return
                self.queue.remove(lowest)
            self.queue.append(
                {"steps": steps, "prio": prio, "born": now(), "max_age": max_age, "gen": self.generation, "label": label}
            )
            self.cv.notify()

    def cancel_all(self) -> None:
        with self.cv:
            self.generation += 1
            self.queue.clear()

    # -- playback
    def _clips(self, step: Step) -> list[Path]:
        line = voice = None
        for voice in self.voices(step):
            line = self.lib.pick(voice, step.action)
            if line:
                break
        if line is None:
            return []
        clips = []
        chirp = self.lib.pick("misc", "chirpgeneric")
        if chirp:
            clips.append(chirp)
        if step.pre:
            pre = self.lib.pick("misc", step.pre)
            if pre:
                clips.append(pre)
        head, tail = AROUND.get(step.action, ((), ()))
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
        return clips

    def run(self) -> None:
        while True:
            with self.cv:
                while not self.queue:
                    self.cv.wait()
                best = max(self.queue, key=lambda q: (q["prio"], -q["born"]))
                self.queue.remove(best)
            if best["gen"] != self.generation or now() - best["born"] > best["max_age"]:
                self.busy = False
                continue  # stale: the moment it was for has passed
            say_log("chatter:", best["label"])
            self.busy = True
            for n, step in enumerate(best["steps"]):
                if best["gen"] != self.generation:
                    break
                clips = self._clips(step)
                if not clips:
                    continue
                self.music.duck = True
                for clip in clips:
                    self.audio.play_voice(clip)
                self.music.duck = False
                nap(random.uniform(0.5, 1.4))
            nap(random.uniform(1.0, 2.5))
            self.busy = False


class Director:
    """Turns events into chatter and music."""

    def __init__(self, cfg: dict, chatter: Chatter, music: Music):
        self.cfg, self.chatter, self.music = cfg, chatter, music
        self.in_pursuit = False
        self.heat = 0
        self.searching = False
        self.intro_pending = False
        self.started_at = 0.0
        self.escaped = False
        self.wrecks: collections.deque = collections.deque(maxlen=4)
        self.next_idle = now() + random.uniform(*cfg["idle_chatter_seconds"])
        self.next_losing_update = 0.0
        self.begun = False  # the pursuit proper has begun (felony level 1, or the game's "resisting arrest"); before it a cop only warns
        self.rammed_at = -1e9  # the last time the suspect rammed a cop in the warning phase
        self.next_dispatch_idle = now() + random.uniform(*cfg["dispatch_idle_seconds"])
        self.st: dict | None = None  # last "[Scanner] state" line: speed, damage, chasers, nearest cop, heading
        self.last_impact = -1e9
        self.stopped_since: float | None = None
        self.stop_said = False
        self.near_since: float | None = None
        self.far_since: float | None = None
        self.next_ambient = 0.0
        self.alive_at = -1e9  # last "[Scanner] alive" heartbeat: the game prints it while the player drives in the world

    # -- helpers
    def say(self, key, cool, steps, prio=2, age=10.0, label=""):
        if self.chatter.ready(key, cool):
            self.chatter.enqueue(steps, prio, age, label or key)

    def want_music(self, state: str) -> None:
        if self.cfg.get("music", True):
            self.music.go(state)

    def touch(self, model) -> None:
        if model and model not in self.chatter.active:
            self.chatter.active.append(model)
            del self.chatter.active[:-8]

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
        self.alive_at = -1e9
        self.in_pursuit = self.searching = self.intro_pending = self.escaped = False
        self.heat = 0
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
        self.in_pursuit, self.heat, self.searching, self.escaped = True, 0, False, False
        self.begun, self.rammed_at = False, -1e9
        self.intro_pending, self.started_at = True, now()
        self.st, self.stopped_since, self.near_since, self.far_since = None, None, None, None
        self.next_ambient = now() + 12
        self.chatter.units.clear()
        self.chatter.active.clear()
        self.music.choose_theme()

    def _begin(self) -> bool:
        """The chase proper starts (the game says the suspect is resisting arrest, or the felony level reaches 1): the
        intro and the opening lines. Until then a cop only warns (a traffic stop). True when it began just now."""
        if self.begun or not self.in_pursuit:
            return False
        self.begun, self.intro_pending = True, False
        self.next_ambient = now() + 12
        self.want_music("intro")
        steps = [Step("self", random.choice(["pursuitstartwanted", "pursuitstartranaway"]), pre="emergency")]
        steps.append(Step("dispatch", "pursuitstartacknowledge"))  # (no place name: it names a district itself)
        self.say("start", 5, steps, prio=4, age=15, label="pursuit start")
        return True

    def on_chaser_warning(self):
        """A cop's siren before the chase: a traffic stop. His lines are the traffic stop ones: the rammed ones when the
        suspect rammed him, the speeding ones in any other case (speeding included)."""
        if not self.in_pursuit or self.begun:
            return
        rammed = now() - self.rammed_at < 15
        steps = [Step("self", "trafficstoprammed" if rammed else "trafficstopspeeding", "static" if rammed else None)]
        steps.append(Step("dispatch", "dispatchacknowledgerequest"))
        self.say("trafficstop", 20, steps, prio=3, label="traffic stop (rammed)" if rammed else "traffic stop")

    def on_resisting(self):
        if not self.in_pursuit:
            self.on_pursuit_start()
        self._begin()

    def on_heat(self, n):
        n = int(n)
        if n == 0:
            return
        if not self.in_pursuit:
            self.on_pursuit_start()
        old, self.heat = self.heat, n
        began = self._begin()  # (the music then is the intro)
        if n == old and not began:
            return
        if n > old and n >= 2:
            self._heat_chain(n)
        if began:
            return
        if not self.intro_pending and self.music.state not in ("intro", "idle") and not self.searching:
            self.want_music("transition")
        elif self.music.state == "idle" and not self.intro_pending:
            self.want_music("heat")

    def _heat_chain(self, n: int) -> None:
        report = random.choice([Step("cross", f"heat{n}", "emergency"), Step("dispatch", f"heat{n}"), Step("self", f"heat{n}", "emergency")])
        steps = [report]
        if n == 5:  # the federal takeover: the patrol units comply, or argue and are reassured, then comply
            if random.random() < 0.5:
                steps.append(Step("other", "heat5acknowledge"))
            else:
                steps += [Step("other", "heat5argue"), Step("dispatch", "heat5reassure"), Step("other", "heat5acknowledge")]
        elif random.random() < 0.4:
            steps.append(Step("other", "acknowledgegeneral"))
        self.chatter.cool.pop(f"heat{n}", None)
        self.say(f"heat{n}", 3, steps, prio=3, age=15, label=f"heat {n}")

    def on_chaser_joined(self, model):
        self.touch(model)
        if not self.begun and now() - self.started_at > 25:  # the chase has gone on without a level or a "resisting" line
            self._begin()
        if self.in_pursuit:
            if random.random() < 0.6:
                self.say("joined", 9, [Step("self", "responding", model=model)], label="unit responding")
            else:
                self.say("joined", 9, [Step("self", "onscene", model=model)], label="unit on scene")

    def on_takedown(self, model):
        self.touch(model)
        self.say("takedown", 18, [Step("self", random.choice(["rammedenemy", "aggressive", "closetoenemy"]), model=model)], label="takedown")

    def on_low_hp(self, model, damage):
        self.touch(model)
        self.say(f"hp{model}", 40, [Step("other", "damagedcheckin"), Step("self", "damaged", "static", model=model)], label="damaged check-in")

    def on_cop_wrecked(self, model):
        self.touch(model)
        t = now()
        self.wrecks.append(t)
        recent = [w for w in self.wrecks if t - w < 25]
        if len(recent) >= 2:
            steps = [Step("self", "multipleunitsdown", "static", model=model), Step("dispatch", "dispatchmultipleunitsdownacknowledge")]
            self.chatter.cool.pop("wreck", None)
            self.say("wreck", 6, steps, prio=3, label="multiple units down")
        else:
            self.say("wreck", 6, [Step("self", "wreck", "static", model=model)], prio=3, label="unit down")

    def on_dismissed(self, model):
        self.say("dismiss", 20, [Step("self", "requestdisengage", model=model)], label="unit dropping back")

    def on_roadblock(self):
        self.say("roadblock", 25, [Step(random.choice(["self", "dispatch"]), "roadblockdeployed")], label="roadblock")

    def on_roadblock_gone(self):
        if not self.in_pursuit:
            return
        who = random.choice(["self", "dispatch"])
        if now() - self.last_impact < 8:  # the suspect hit it
            self.say("rbresult", 12, [Step(who, "roadblockhit")], label="roadblock hit")
        else:
            self.say("rbresult", 12, [Step(who, "roadblockmissed")], label="roadblock missed")

    def on_state(self, heat, speed, damage, chasers, nearest, heading):
        """The pursuit's status line (every 1.5 s): impacts, a stop, cops close or far."""
        t = now()
        speed, damage, chasers, nearest = float(speed), float(damage), int(chasers), float(nearest)
        prev = self.st
        self.st = {"t": t, "speed": speed, "damage": damage, "chasers": chasers, "nearest": nearest, "heading": float(heading)}
        if not self.in_pursuit:
            return
        if prev:
            jump = damage - prev["damage"]
            if (jump >= 0.04 or (prev["speed"] >= 15 and speed < 0.4 * prev["speed"])) and t - self.last_impact > 6:
                self.last_impact = t
                if not self.begun:  # before the chase: a hit on the cop who is stopping him
                    if 0 <= nearest < 20:
                        self.rammed_at = t
                        self.say("trafficstop_ram", 12, [Step("self", "trafficstoprammed", "static"), Step("dispatch", "dispatchacknowledgerequest")], prio=3, label="traffic stop (rammed)")
                elif jump >= 0.12 and random.random() < 0.5:
                    self.say("impact", 8, [Step("self", "enemycrashed")], prio=3, label="suspect crashed")
                elif 0 <= nearest < 20:
                    self.say("impact", 8, [Step("self", "rammedenemy")], prio=3, label="suspect hit")
                else:
                    self.say("impact", 8, [Step("self", "hittraffic")], prio=3, label="suspect hit traffic")
        if speed < 2.5 and chasers:  # stopped with cops about
            self.stopped_since = self.stopped_since or t
            if t - self.stopped_since > 3 and not self.stop_said:
                self.stop_said = True
                self.say("stopped", 15, [Step("self", "busting")], prio=3, label="suspect stopped")
        elif speed >= 6:
            self.stopped_since, self.stop_said = None, False
        if 0 <= nearest < 25:
            self.near_since = self.near_since or t
            if t - self.near_since > 4:
                self.say("close", 25, [Step("self", "closetoenemy")], label="cop close to the suspect")
        else:
            self.near_since = None
        if nearest > 150:
            self.far_since = self.far_since or t
        else:
            if self.far_since and t - self.far_since > 6 and 0 <= nearest < 80:
                self.say("regained", 30, [Step("self", "foundenemy", "emergency")], prio=3, label="suspect found again")
            self.far_since = None

    def _ambient(self) -> None:
        """Talk that fits the moment, every few seconds of a pursuit: what the cops would say about how it is going."""
        st, t = self.st, now()
        if not st or t - st["t"] > 6:
            return
        near, far = 0 <= st["nearest"] < 40, st["nearest"] > 120
        pool = [
            (1, "amb_onscene", 30, [Step("self", "onscene")], "unit on scene"),
            (1, "amb_ack", 30, [Step("self", "acknowledgegeneral")], "unit acknowledges"),
        ]
        if near:
            pool += [
                (3, "amb_close", 30, [Step("self", "closetoenemy")], "cop close to the suspect"),
                (2, "amb_aggr", 40, [Step("self", "aggressive"), Step("other", "acknowledgegeneral")], "cops move in"),
                (1, "amb_pass", 40, [Step("self", "passive"), Step("other", "acknowledgegeneral")], "cops hold back"),
            ]
        if far:
            pool += [(3, "amb_backup", 45, [Step("self", "requestbackup"), Step("dispatch", "backupontheway")], "backup requested")]
        if st["speed"] > 40:
            pool += [(3, "amb_sitrep", 45, [Step("dispatch", "requestsitrep"), Step("self", "sitrep")], "situation report")]
        if st["damage"] > 0.4:
            pool += [(2, "amb_dmg", 60, [Step("self", "sitrep")], "report on the damaged suspect")]
        if t - self.started_at > 60 and self.heat >= 3:
            pool += [(1, "amb_pull", 90, [Step("self", "requestdisengage"), Step("cross", "donotdisengage")], "cop asks to drop back")]
        ready = [p for p in pool if self.chatter.cool.get(p[1], 0) <= t]  # (cooldowns are set scaled, see below)
        if not ready:
            return
        w, key, cool, steps, label = random.choices(ready, weights=[p[0] for p in ready])[0]
        self.say(key, cool * self.cfg["ambient_cooldown_scale"], steps, label=label)

    def on_searching_start(self):
        if self.searching or not self.in_pursuit:
            return
        self.searching = True
        self.say("losing", 15, [Step("self", "losing"), Step("dispatch", "dispbreakaway", "emergency")], prio=3, label="losing the suspect")
        self.next_losing_update = now() + random.uniform(18, 30)
        if not self.intro_pending and self.music.state not in ("intro",):
            self.want_music("cooldown_high")

    def on_searching_stop(self):
        if not self.searching:
            return
        self.searching = False
        if self.in_pursuit and not self.intro_pending:
            self.want_music("heat")

    def on_escaped(self):
        self.in_pursuit, self.searching, self.escaped = False, False, True
        self.chatter.cancel_all()
        self.chatter.cool.clear()
        self.say("lost", 5, [Step(random.choice(["self", "dispatch"]), "lost"), Step("dispatch", "lostacknowledge")], prio=4, age=15, label="suspect lost")
        self.want_music("cooldown_low")

    def on_busted(self):
        self.in_pursuit, self.searching = False, False
        self.chatter.cancel_all()
        self.chatter.cool.clear()
        self.say("busted", 5, [Step("self", "arrest"), Step("dispatch", "arrestacknowledge")], prio=4, age=15, label="suspect arrested")
        self.want_music("busted")

    def on_player_wrecked(self):
        self.in_pursuit, self.searching = False, False
        self.chatter.cancel_all()
        self.chatter.cool.clear()
        self.say("crashed", 5, [Step("self", "enemycrashed")], prio=4, age=15, label="suspect crashed")
        self.want_music("busted")

    def on_pursuit_over(self):
        was = self.in_pursuit
        self.in_pursuit, self.searching, self.intro_pending = False, False, False
        self.heat = 0
        if was:  # over without escape, bust or wreck: treated as an escape
            self.chatter.cancel_all()
            if self.music.state in ("intro", "heat", "transition", "cooldown_high"):
                self.want_music("cooldown_low")
            self.escaped = True

    def on_garage_enter(self):
        if self.escaped or self.music.state == "cooldown_low":
            self.escaped = False
            self.want_music("escaped")
        else:
            self.want_music("idle")

    # -- time-driven talk
    def tick(self, game_running: bool) -> None:
        t = now()
        if self.in_pursuit and not self.searching and not self.intro_pending and t >= self.next_ambient \
                and not self.chatter.queue and not self.chatter.busy:
            lo, hi = self.cfg["pursuit_chatter_seconds"]
            self.next_ambient = t + random.uniform(lo, hi) * (0.75 if self.heat >= 4 else 1.0)
            self._ambient()
        if self.in_pursuit and self.searching and t >= self.next_losing_update:
            self.next_losing_update = t + random.uniform(20, 35)
            self.say("losingupdate", 15, [Step("dispatch", "losingupdate")], label="losing update")
        if not self.in_pursuit and self.in_world and game_running and t >= self.next_idle and not self.chatter.queue:
            self.next_idle = t + random.uniform(*self.cfg["idle_chatter_seconds"])
            self._idle()

    def _idle(self) -> None:
        r = random.random()
        if now() >= self.next_dispatch_idle and r < 0.5:  # one clip holds a cop and dispatch talking: rare
            self.next_dispatch_idle = now() + random.uniform(*self.cfg["dispatch_idle_seconds"])
            steps = [Step("dispatch", "dispatchidletalk")]
        elif r < 0.3:
            steps = [Step("dispatch", "idletalk")]
        else:
            call = random.choice(["dispatchcallspeeding", "dispatchcallhitandrun", "dispatchcallstreetracing", "dispatchcalldamagetoproperty", "dispatchcallunknowndescription"])
            steps = [Step("dispatch", call, "emergency"), Step("self", "callresponding"), Step("dispatch", "dispatchacknowledgerequest")]
        self.chatter.enqueue(steps, prio=1, max_age=20, label="free roam")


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


def main() -> None:
    global SPEED, DRY
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(Path(__file__).with_name("config.json")))
    ap.add_argument("--dry-run", action="store_true", help="print what would play, no sound")
    ap.add_argument("--replay", help="feed this log file instead of following the live one")
    ap.add_argument("--speed", type=float, default=1.0, help="clock factor for --replay")
    args = ap.parse_args()
    if not Path(args.config).exists():
        sys.exit(f"no {args.config}: copy config.example.json to config.json and set the paths in it")
    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    SPEED, DRY = args.speed, args.dry_run
    garage = [re.compile(p) for p in cfg.get("garage_patterns", [])]
    lib = Library(cfg["chatter_root"])
    audio = Audio(cfg)
    music = Music(cfg, audio)
    chatter = Chatter(cfg, lib, audio, music)
    director = Director(cfg, chatter, music)
    threading.Thread(target=chatter.run, daemon=True).start()

    def music_loop():
        while True:
            music.tick()
            time.sleep(0.03)

    threading.Thread(target=music_loop, daemon=True).start()
    say_log("scanner ready;", len(lib.profiles("cop")), "cop voices,", len(music.themes), "music themes")
    running, checked = True, 0.0
    source = (l.rstrip("\r\n") for l in open(args.replay, encoding="utf-8", errors="replace")) if args.replay else follow(Path(cfg["log"]))
    for line in source:
        if args.replay:
            time.sleep(0.02)
        if not args.replay and not args.dry_run and now() - checked > 10:
            checked, running = now(), game_running()
        director.tick(running or bool(args.replay))
        if line is None:
            continue
        ev = parse(line, garage)
        if ev:
            say_log("event:", ev[0], *ev[1])
            director.handle(*ev)
    if args.replay:
        nap(30)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
