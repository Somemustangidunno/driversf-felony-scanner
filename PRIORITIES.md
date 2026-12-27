# Chatter priorities

How the scanner decides what is said first, what waits, and what is cut. All of it is in `scanner.py` (`P_*` constants,
`Chatter.enqueue`, `Chatter._loop`). Cooldown = least seconds between two lines with the same key; age = seconds a line may wait
for its turn before it is dropped ("not worth saying any more").

## Levels (higher goes first)

| Level | Name | Lines |
| --- | --- | --- |
| 7 | `P_CROSS` | Cross takes over |
| 6.5 | `P_BULLHORN` | a cop's bullhorn ("close to the suspect", "suspect stopped", "busted in a few seconds", bullhorn variants), comms back (dispatch: comms are rerouted) |
| 6 | `P_CRITICAL` | unit down, multiple units down, state units (felony 3 by speed), federal takeover (felony 5 level), suspect in custody, suspect lost, busted/escaped lines |
| 5 | `P_HIT` | cop rammed by the suspect (with its hit zone), suspect hit by a cop |
| 4 | `P_IMPORTANT` | pursuit start, level reports (felony 2, 3, 4, 6), roadblock requested (approved or denied), roadblock ahead / hit / missed, suspect found again, losing the suspect, rhino hit, helicopter (air support approved, on station, going down, midair collision), other bullhorn lines without a known cop |
| 3 | `P_EVENT` | suspect stunt (jump, roll, spin), part gone (fell off), takedown, suspect hit traffic, suspect on the brakes, traffic stop, driver pulling over, suspect evaded the bust |
| 2 | `P_AMBIENT` | what can be said later: unit responding / on scene, backup on scene, damaged check-in, unit dropping back, suspect crashed, suspect's damage reported, losing update, the random pursuit talk (sitrep, close, pass, helicopter talk ...), follow-ups on requests, part loose (hanging), air support denied, helicopter low on fuel / disengaging, backup reply |
| 1 | `P_IDLE` | free-roam talk |

## What cuts what

- **Only a line that opens with static cuts what is being said, mid-clip and at once:** a hit (`rammed`), a unit down (`wreck`) (and the
  traffic-stop-rammed line has static too, but is not an interrupter). It cuts only lines of a lower level.
- **Every other line waits for the clip being said to end**; if it is two levels or more above what is being said (or critical and above), the rest of
  that talk is dropped (it yields), so the important line follows the clip, not the whole exchange.
- **A unit that is wrecked stops at once, whatever it was saying** (a bullhorn too): its queued lines are dropped and the wreck line plays.
  A wrecked unit's bullhorn is the one thing a wreck cuts out of order; any other bullhorn (6.5) is said before a wreck (6) and a wreck waits for it.
- A cutscene holds all talk except critical lines (level 6).
- A line of level 3 or higher clears only the queued idle free-roam talk (level 1); the routine talk (level 2) keeps its turn and is said later, unless it
  outlives its age. The queue holds 4 lines at most (the lowest is dropped for a higher one).
- Lines are taken highest level first, oldest first at the same level.
- A static or emergency tone always plays to its end before the unit speaks (the unit speaks the moment it is over). "Several units down" and
  "dispbreakaway" always come with the emergency tone.
- Comms jammed: every unit plays static only until dispatch's comms back line has played (dispatch itself still speaks). A jam lasts 8-15 s, is rare (about a 4% roll per idle tick, at most one per 300 s).

## Ages (how long a line may wait for its turn)

Urgent talk is old news in seconds; what is not urgent can wait.

| Age | Lines |
| --- | --- |
| 3-4 s | hits (cop rammed by the suspect, suspect hit by a cop), takedown, bullhorn "close" |
| 6-8 s | roadblock ahead, roadblock hit / missed (8), suspect hit traffic (6), suspect evaded the bust |
| 10-12 s | suspect stunt (10), part gone (12), suspect stopped, crashed |
| 15-20 s | level reports, takeovers, arrests, lost, wrecks (25), pursuit start, comms back, damaged check-in (20), backup reply (20), found again / losing (20), suspect's damage reported (15) |
| 25-30 s | unit responding / on scene (25), unit dropping back (30), losing update (30), follow-ups (30), part loose (120, dropped when the part falls off), the random pursuit talk (30) |

## Cooldowns that matter

| Line | Cooldown |
| --- | --- |
| cop rammed by the suspect | 60 s per unit; 10 s between any two |
| suspect hit by a cop (`rammedenemy`) | 20 s global; 10 s between any two hit lines |
| unit down | 60 s per unit; 1.2 s between two |
| damaged check-in | 180 s |
| Cross takes over | once per pursuit |
| suspect stunt | 12 s |
| part gone / part loose | 5 s between two part lines; a hanging part is queued at once like other talk |
| suspect on the brakes | 45 s (slowing >= 3.5 m/s per s for 2.5 s, from 11 m/s up) |
| roadblock requested | 40 s |
| bullhorn "close" | 25 s |
| losing the suspect | said only after 3 s lost |
| comms back | once per jam |

A line that waited longer than its age is not said at all.

## Voices of federal cars

A federal car (every car from felony level 5; an interceptor, SWAT truck or the Corvette at any level) has any of the usual voices: fed1 or fed2 with a flat 65% chance, otherwise one of the patrol voices. Parts hanging or falling off while the suspect is out of sight are said once the suspect is found again, and a repaired part can be called out again.

Parts: a hanging or lost part is told with a line of that very part (any voice that has one: `=loose`/`=gone` and the part's tag), always. With no such line anywhere a hanging part gets the general "parts are coming off" line with a 50% chance. The general damage report ("minor"/"major") is a chance per hit: never for a gain under 0.06 damage, else 20% + twice the gain (at most 90%), at most one per 25 s. There are no recordings of a door or trunk falling off: the nearest lines stand in (`EXTRA_TAGS` in tools/tag_lines.py).

## Lines that fit the moment

`tools/tag_lines.py` tags lines by what they say and by the ten codes in them; a tagged line is said only when the moment asks for its tag.

- Rolling roadblocks (10-75), vehicle boxes (10-65) and chicanes (10-82) are called for like any other move, though the game's cops do none (the user's wish).
- `rhino` (10-44): asked for, and answered by dispatch, from felony level 4, where the Raptor comes.
- `strike` (10-39, 10-45, ram, spin): the unit that rams, and now and then a unit that moves in. `again`: within 45 s of such a ram. `fallback`: when the cops hold back.
- Found again, the suspect has to be gone for 8 s (else 3) before a unit loses him again, for 25 s.
- A clip comes again only when every other that fits the moment was heard.
