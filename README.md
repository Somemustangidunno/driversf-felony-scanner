# dsf-scanner

Police-scanner radio chatter and pursuit music for **Driver: San Francisco**, played by a small program that reads the
game's `Driver.log`. It runs next to the game and mixes over its sound; it changes nothing in the game itself.

- **Chatter**: dispatch, patrol units and commanders talk on the radio about what happens in your pursuit: a pursuit
  starting, the felony level going up, a unit damaged or wrecked, roadblocks, a cop close to you or losing you, you
  being busted or wrecked or escaping. It follows the structure of the Unit Vehicles addon's radio (key-up chirp, static
  or an emergency tone before some lines, follow-up chains such as *damaged check-in then the damaged unit's reply*, the
  level-5 federal takeover with its arguing and reassurance), and adds free-roam dispatch talk.
- **Helicopter**: not a unit of the game, a voice: from felony level 3 up it has a 1 in 3 chance every 2 minutes to be requested (dispatch It has no timer of its own: its lines are in the ambient talk with their weights (and the air voice says part of the generic unit lines it has recordings of: stunts, losing the suspect, roadblocks, a situation report), now and then it asks a damaged unit "you guys okay down there?". While it is on station the scanner writes `Common/UserLuaScripts/felonyrework/airsupport.txt` (next to Driver.log's folder; `air_flag` in the config overrides the path) and the Felony Rework widens the cops' radius by half until it leaves.
  approves; a refusal is only voiced now and then), stays 2 to 3 minutes (5 to 6 from level 5), talks, and leaves; once per level; it may have
  a midair collision (1.5%, it stays) or go down (0.3%, it leaves), decided when it comes and happening about halfway through its stay.
- **Cross**: when the game says Cross's Corvette is in the chase he speaks with his own voice, and answers a refused roadblock or backup.
- **Music**: intro, shuffled heat songs, a transition on a felony level change, cooldown (high while the cops are
  losing you, low after), busted and escaped, from a Unit Vehicles music theme. The music ducks while a line is spoken,
  and songs follow each other without a pause.

## What you need

- Windows, Python 3.10 or newer, and `pip install -r requirements.txt` (pygame).
- Driver: San Francisco 1.04 with a mod that writes the event lines (below).
- **The audio**: the radio lines (`chatter2/<voice profile>/<action>/*.mp3`) and the pursuit songs
  (`uvpursuitmusic/<theme>/{intro,heat,transition,cooldown/{high,low},busted,escaped}/default`) of the Unit
  Vehicles addon for Garry's Mod. They are **not included** and are not ours to share: point the config at your own
  copy.

## Set up

1. Copy `config.example.json` to `config.json` and set `log` (the game's `Driver.log`), `chatter_root` and
   `music_root`.
2. Start `run.cmd` (or `python scanner.py`) before or after the game. Turn the game's own radio music off.
3. Without a mod that prints the extra lines, the scanner still reacts to the lines the game itself prints (felony
   level changes, cops joining, takedowns, busted, wrecked, escaped); the rest, below, needs them.

With the Felony Rework patches an escape in a damaged car is not complete until the car is repaired (the game prints `[Scanner] repair needed` before the escape and `[Scanner] repaired` after): the cooldown music goes on, dispatch says nothing, and the cooldown song loops, and the "lost" lines and the escaped music play once the car is repaired (or swapped; a mission just stops the music) (`samples/repair-escape.log` shows it).

Test without the game or any sound: `python scanner.py --dry-run --replay samples/pursuit-sim.log --speed 8`.
Every event and every clip it plays goes to `scanner.log`.

## Settings (`config.json`)

| Key | |
|---|---|
| `chatter`, `music` | switch either off |
| `chatter_volume`, `music_volume`, `duck_volume` | 0 to 1; the music's volume while a line is spoken |
| `theme`, `theme_blacklist` | a theme folder name, or `random`; folders never chosen |
| `pursuit_chatter_seconds` | time between the unprompted lines of a pursuit (lower: they talk more) |
| `ambient_cooldown_scale` | how soon the same kind of line may come back (1: the defaults, lower: sooner) |
| `idle_chatter_seconds`, `dispatch_idle_seconds` | free roam (only while you drive in the world) |
| `after_pursuit_quiet_seconds` | no free-roam talk for this long after a pursuit |
| `line_blacklist`, `lines_index` | regular expressions; a line whose transcript (built with `python tools/index_lines.py`, needs faster-whisper, kept on your machine) matches is never played: the game has no air support, spike strips or second suspect |
| `garage_patterns` | regular expressions of a log line that means "entered a garage" (plays the escaped song); none known yet |

## The log lines it reads

From the game: `Presence set to Trying To Lose The Cops` (pursuit start), `GETAWAY CONSIDERED RESISTING ARREST` (the
intro), `getawaysettings changed to HeatN`, `[Scanner] car joined id=X model=N` (each chaser has its own id and voice), `MODEL ID: N TAKING DOWN`, `... FOLLOWING AT LOW
HP`, `FELONY ROADBLOCK SPAWNED`, `HEAT TABLE SEARCHING SET TO TRUE/FALSE`, `SHOW ESCAPED PROMPT`, `SAVE GAME called ...
got busted / got wrecked`, `Pursuit census (over)`, `GAMESTATE>Game Started`.

From a mod (the SFPD edition's felony patches, `game-mods/felony-rework` in
[driversf-forza-sfpd](https://github.com/)): `[Scanner] alive` every 5 s while you drive in the world (free-roam
chatter waits for it, which also keeps it quiet in menus and while paused), `[Scanner] state heat=.. speed=..
damage=.. chasers=.. nearest=.. heading=.. rb=.. cut=..` every 1.5 s of a pursuit (stops, cops close or far, the distance to a roadblock, a cutscene running),
`[Scanner] collision with=cop|traffic|roadblock|world resp=player|other force=N`, `[Scanner] escaping started|stopped` and
`[Scanner] cop_wrecked model=N`.

## Notes

- Each chasing car keeps one voice for the pursuit; lines too old to matter are dropped; no clip repeats until about
  sixty others have played; an ending pursuit cancels what was queued for it.
- No helicopter lines and no vehicle-description lines (the recordings cover too few cars).
- Not done: lines for cop-mission pursuits (you as the cop), a garage-entry signal, a compass for the "heading north" lines.

## Licence and credits

MIT (see `LICENSE`). The chatter structure is modelled on the Unit Vehicles addon's radio behaviour (reimplemented, no
code copied); its recordings are its authors'.

- **Playing as a cop** (**work in progress**: lightly tested, expect gaps and bugs; no state or federal takeover is triggered in cop mode yet): the game's cop pursuit prints `[Scanner] cop start` / `cop end how=busted|wrecked|escaped`, a state line about the suspect and the same events, so the music and the talk are those of the suspect's pursuit (the suspect is "the player"); when he gets away it is over (his lost lines and the escaped music).
