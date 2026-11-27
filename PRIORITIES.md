# Chatter priorities

How the scanner decides what is said first, what waits, and what is cut. All of it is in `scanner.py` (`P_*` constants,
`Chatter.enqueue`, `Chatter._loop`). Cooldown = least seconds between two lines with the same key; age = seconds a line may wait
for its turn before it is dropped ("not worth saying any more").

## Levels (higher goes first)

| Level | Name | Lines |
| --- | --- | --- |
| 7 | `P_CROSS` | Cross takes over |
| 6.5 | `P_BULLHORN` | a cop's bullhorn: "close to the suspect" (bullhorn variant), "suspect stopped" (bullhorn variant), "busted in a few seconds" (bullhorn variant) |
| 6 | `P_CRITICAL` | unit down, multiple units down, state units (felony 3 by speed), federal takeover (felony 5 level), suspect in custody, suspect lost, busted/escaped lines |
| 5 | `P_HIT` | cop rammed by the suspect (with its hit zone), suspect hit by a cop |
| 4 | `P_IMPORTANT` | pursuit start, level reports (felony 2, 3, 4, 6), suspect stunt (jump, roll, spin), part gone (fell off), roadblock requested (approved or denied), roadblock ahead / hit / missed, suspect found again, losing the suspect, rhino hit, helicopter (air support approved, on station, going down, midair collision), comms back, other bullhorn lines without a known cop |
| 3 | `P_EVENT` | traffic stop, unit responding / on scene, backup on scene, takedown, damaged check-in, unit dropping back, suspect hit traffic, suspect crashed, suspect's damage reported, driver pulling over, suspect evaded the bust, losing update |
| 2 | `P_AMBIENT` | the random pursuit talk (on scene, sitrep, close, pass, helicopter talk, drop-back request ...), follow-ups on requests, part loose (hanging), air support denied, helicopter low on fuel / disengaging, backup reply |
| 1 | `P_IDLE` | free-roam talk |

## What cuts what

- **Only a line that opens with static cuts what is being said, mid-clip and at once:** a hit (`rammed`), a unit down (`wreck`) (and the
  traffic-stop-rammed line has static too, but is not an interrupter). It cuts only lines of a lower level.
- **Every other line waits for the clip being said to end**; if it is two levels or more above what is being said (or critical and above), the rest of
  that talk is dropped (it yields), so the important line follows the clip, not the whole exchange.
- **A unit that is wrecked stops at once, whatever it was saying** (a bullhorn too): its queued lines are dropped and the wreck line plays.
  A wrecked unit's bullhorn is the one thing a wreck cuts out of order; any other bullhorn (6.5) is said before a wreck (6) and a wreck waits for it.
- A cutscene holds all talk except critical lines (level 6).
- A line of level 3 or higher clears the queued idle and routine (levels 1 and 2) talk that has not started; the queue holds 4 lines at most (the
  lowest is dropped for a higher one).
- Lines are taken highest level first, oldest first at the same level.
- A static or emergency tone always plays to its end before the unit speaks (the unit speaks the moment it is over). "Several units down" and
  "dispbreakaway" always come with the emergency tone.
- Comms jammed: every unit plays static only until dispatch's comms back line has played (dispatch itself still speaks).

## Cooldowns and ages that matter

| Line | Cooldown | Age |
| --- | --- | --- |
| cop rammed by the suspect (per unit) | 60 s per unit; 10 s between any two | 3 s |
| suspect hit by a cop (`rammedenemy`) | 20 s global, 10 s between any two hit lines | 3 s |
| unit down | 60 s per unit; 1.2 s between two | 25 s |
| damaged check-in | 180 s | 10 s |
| Cross takes over | once per pursuit | 15 s |
| suspect stunt | 12 s | 8 s |
| part gone / part loose | 5 s between two part lines; hanging parts wait 20-60 s | 8 s / 10 s |
| roadblock requested | 40 s | 10 s |
| bullhorn "close" | 25 s | 4 s |
| losing the suspect | 3 s search flap; said only after 3 s lost | 20 s |
| comms back | once per jam | 20 s |

A line that waited longer than its age is not said at all (hits and the bullhorn are old news after 3-4 s).
