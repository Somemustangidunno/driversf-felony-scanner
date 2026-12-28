# driversf-felony-scanner

Police-scanner radio chatter and pursuit music for **Driver: San Francisco**, played by a small program that reads the
game's `Driver.log`. It runs next to the game and mixes over its sound; it changes nothing in the game itself.

AI Assisted

- **Chatter**: Features freeroam chatter, pursuit chatter and search chatter totalling to roughly 20000 lines of chatter. Features dispatch and 12 police profiles with 2 additional ones for federal units [felony 5+]
Units dynamically react to what you do in-game [requires felony patches from the main mod to fully work]
- **Helicopter**: Chatter only, but increases vision radius of any unit that spawns during the time it's active. During felony level 3 up it has a 1 in 3 chance every 2 minutes to be requested (can be refused), stays 2 to 3 minutes (5 to 6 from level 5 / 6), talks, and leaves; once per level;
  it may have a midair collision (1.5%, it stays) or go down (0.3%, it leaves), decided when it comes and happening about halfway through its stay.
- **Cross**: Decided Rockport and Palmont weren't good enough for him, so he came to San Francisco. Includes cut beta chatter from Cross.
- **Music**: Dynamic music depending on what's happening, supports NFS Undercover and NFS Most Wanted music.

## What you need

- Windows, Python 3.10 or newer, and `pip install -r requirements.txt` (pygame, and pycaw for the game-sound dip below).
- Driver: San Francisco 1.04 with a mod that writes the event lines (below).
- **The audio**: https://drive.google.com/drive/folders/1S295wQ7VMO5pyJ6BZaLWRdvf5_b4hnDd?usp=sharing

## Set up 
note: doesn't need to be in the game's folder, can be anywhere

1. Start `run.cmd` (or `python scanner.py`) before or after the game. The first time, a window opens for each thing it needs
   and asks you to choose it: the game's `Driver.log` (a file), the chatter folder (the folder that holds `dispatch`, `cop1`, `cop2` ... and the other voice folders), and a folder for each
   pursuit music: NFS Undercover's (the folder that holds `uctheme1`, `uctheme2` ...), NFS Most Wanted's (`MWTheme1`, `MWTheme2` ...), NFS Rivals' (`Rivals`) and NFS Heat's (`HeatDay` and `HeatNight`, or `nfsheatday` and `nfsheatnight` as the download has them: the
   Unit Vehicles themes' `sound/uvpursuitmusic` folders). Cancel a music window if you don't have that music. The choices are saved in `config.json`
   (`log`, `chatter_root`, `music_root_undercover`, `music_root_mostwanted`, `music_root_rivals`, `music_root_heat`; a path or a list of paths).
   `python scanner.py --setup` asks again; `--no-gui` never opens the windows.
2. Every time it starts, a small window asks which music to play: NFS Undercover, NFS Most Wanted, NFS Rivals, NFS Heat (day)
   or NFS Heat (night) (the ones that are set up), or no music. A second window then asks whether to play the police radio chatter. So you can have music without chatter,
   chatter without music, or both. Each window starts on your last answer. `--music undercover|mostwanted|rivals|heatday|heatnight|off` and
   `--chatter on|off` answer them from the command line. Music is optional at setup: cancel the music folder windows for
   chatter only.
   A third window (with the chatter on) asks whether to turn the game's sound down while the radio talks: the game's engines and
   effects dip to `duck_game_volume` (60%) of their volume under each exchange and come back after it, as in the Need for Speed
   games (it sets Driver.exe's own volume in the Windows mixer, and leaves it alone if you change it there meanwhile). `--duck-game on|off`
   answers it from the command line. A scanner closed while the game was turned down puts it back at its next start (`game_duck.json`).
   NFS Rivals' heat songs follow the felony level: `intensity_01` at levels 1 and 2, `intensity_02` at 3 and 4, `intensity_03` at 5 and 6.
   NFS Heat's pursuit and escape songs have a folder per level (`heat/1` ... `heat/6`, `escaped/1` ... `escaped/6`; its `default` folders are level 6:
   rename them to `6`). A part a theme does not have is skipped: NFS Heat has no intro (the pursuit song starts at once). Its `escaped`
   songs are its cooldown songs (named `cooldown...`): they play while the cops are losing you (searching), and the music stops once you
   have escaped. NFS Heat and NFS Rivals have no transition (Heat's is a silent file): when
   the felony level changes, a song of the new level starts at once.
   Each Most Wanted theme is one of its songs (picked at random at the start, or named with `theme`): all of its songs play at random. Its heat songs carry the felony level in their names (`t1heat2a`: levels 1 and 2, `t1heat3a`: level 3 ... `t1heat6a`: level 6): set `"heat_songs_by_level": true` in `config.json` and only the songs of the current level play. Its other parts (intro, transition, cooldown, busted, escaped, busting) are always picked at random.
4. Turn the game's own radio music off.
5. Without a mod that prints the extra lines, the scanner still reacts to the lines the game itself prints (felony
   level changes, cops joining, takedowns, busted, wrecked, escaped); the rest, below, needs them.

With the Felony Rework patches an escape in a damaged car is not complete until the car is repaired (the game prints `[Scanner] repair needed` before the escape and `[Scanner] repaired` after): the cooldown music goes on, dispatch says nothing, and the cooldown song loops, and the "lost" lines and the escaped music play once the car is repaired (or swapped; a mission just stops the music) (`samples/repair-escape.log` shows it).

Every game session's radio is logged in `logs/said-<date>-<time>.tsv` (a new file at each game start; a session where nothing
was said leaves none): a row per clip with the time, the felony level, the exchange, its step, the voice, the clip and its
transcript (from `lines_index.jsonl`), and `cut` when it was cut short. `scanner.log` has everything else (the events).

Test without the game or any sound: `python scanner.py --dry-run --replay samples/pursuit-sim.log --speed 8`.
Every event and every clip it plays goes to `scanner.log`.

## Settings (`config.json`)

| Key | |
|---|---|
| `chatter`, `music` | switch either off (the start-up windows set them each time; `music_set_last`, `chatter_last`: their last answers) |
| `chatter_volume`, `music_volume`, `duck_volume` | 0 to 1; the music's volume while a line is spoken |
| `duck_game_volume` | 0 to 1 (0.6): the game's sound while a line is spoken, a share of its volume (the start window turns it on) |
| `duck_volume_mostwanted`, `duck_volume_heatday`, `duck_volume_heatnight` (`duck_volume_<set>`) | a music set's own level while a line is spoken; defaults: `duck_volume` + 0.4 for Most Wanted (mastered about 3 dB quieter), + 0.25 for NFS Heat (its quieter mix stays audible under a line), `duck_volume` for the others |
| `music_volume_heatday`, `music_volume_heatnight` (`music_volume_<set>`) | a music set's own volume when no line is spoken; default 0.9 for NFS Heat, `music_volume` for the others |
| `heat_songs_by_level` | `false` (default): every heat song of a theme plays at random; `true`: Most Wanted's heat songs follow the felony level by the number in their names |
| `theme`, `theme_blacklist` | a theme folder name, or `random`; folders never chosen |
| `pursuit_chatter_seconds` | time between the unprompted lines of a pursuit (lower: they talk more) |
| `ambient_cooldown_scale` | how soon the same kind of line may come back (1: the defaults, lower: sooner) |
| `idle_chatter_seconds`, `dispatch_idle_seconds` | free roam (only while you drive in the world) |
| `after_pursuit_quiet_seconds` | no free-roam talk for this long after a pursuit |
| `line_blacklist`, `lines_index` | regular expressions; a line whose transcript (built with `python tools/index_lines.py`, needs faster-whisper, kept on your machine) matches is never played: the game has one suspect. `lines_skip.txt` names those files already, so no transcripts are needed for them |
| `garage_patterns` | regular expressions of a log line that means "entered a garage" (plays the escaped song); none known yet |

## The log lines read:

From the game: `Presence set to Trying To Lose The Cops` (pursuit start), `GETAWAY CONSIDERED RESISTING ARREST` (the
intro), `getawaysettings changed to HeatN`, `[Scanner] car joined id=X model=N` (each chaser has its own id and voice), `MODEL ID: N TAKING DOWN`, `... FOLLOWING AT LOW
HP`, `FELONY ROADBLOCK SPAWNED`, `HEAT TABLE SEARCHING SET TO TRUE/FALSE`, `SHOW ESCAPED PROMPT`, `SAVE GAME called ...
got busted / got wrecked`, `Pursuit census (over)`, `GAMESTATE>Game Started`.

From the main mod (felony patches, `game-mods/felony-rework` in
[driversf-forza-custom](https://github.com/Somemustangidunno/driversf-forza-custom): `[Scanner] alive` every 5 s while you drive in the world (free-roam
chatter waits for it, which also keeps it quiet in menus and while paused), `[Scanner] state heat=.. speed=..
damage=.. chasers=.. nearest=.. heading=.. rb=.. cut=..` every 1.5 s of a pursuit (stops, cops close or far, the distance to a roadblock, a cutscene running),
`[Scanner] collision with=cop|traffic|roadblock|world resp=player|other force=N`, `[Scanner] escaping started|stopped` and
`[Scanner] cop_wrecked model=N`.

## Notes

- Directly based on [Unit Vehicles](https://steamcommunity.com/sharedfiles/filedetails/?id=3656102216)
- No vehicle-description lines (the recordings cover too few cars).
- Not done: lines for cop-mission pursuits (you as the cop), a garage-entry signal, heading north / south / west / east lines implementation

## Licence and credits

MIT (see `LICENSE`). The chatter structure is modelled on the Unit Vehicles addon's radio behaviour (reimplemented, no
code copied); its recordings are its authors'.

- **Playing as a cop** (**work in progress**: lightly tested, expect gaps and bugs; no state or federal takeover is triggered in cop mode yet): the game's cop pursuit prints `[Scanner] cop start` / `cop end how=busted|wrecked|escaped`, a state line about the suspect and the same events, so the music and the talk are those of the suspect's pursuit (the suspect is "the player"); when the suspect gets away it is over (lost lines and the escaped music).
