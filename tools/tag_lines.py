#!/usr/bin/env python3
"""Tag the transcribed lines (lines_index.jsonl, from tools/index_lines.py) by what they say, into lines_tags.json.

    python tools/tag_lines.py

A tag marks a line that fits only some situations: a roadblock line that names spikes, or an opening on the left, the
middle or the right, or that asks for a roadblock. The scanner plays a tagged line only when the situation has that tag, and
an untagged line anywhere. The files stay on your machine (git-ignored): they are transcripts of someone else's recordings.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent

RIGHT = r"(?<!all )(?<!that's )(?<!you're )\bright\b(?! now| through| to| at| here| away| there| in| behind| on| after| into| ahead)"

# action -> {tag: regular expression on the transcript}
RULES = {
    "roadblockdeployed": {
        "spikes": r"spike|1067|\bstrip",
        "request": (r"request|\b(get|got|start|started|going|put|set|need|send|call|run|let's get)\b.{0,25}(\b10-?73\b|\b1073\b|road ?block|\bblock\b)|\b(1073|10-?73)\b.{0,15}(started|going|please|asap)|set (one )?up", r"ready|any second|on top of|standing by|in place|deployed|we got (your|you)|\bclosing\b"),  # (the words of a request, the words of a report that one is up: not a request)
        "left": r"\bleft\b",
        "right": r"\bright\b",
        "middle": r"\bmiddle\b|\bcenter\b|\bcentre\b|\bcentral\b|\bgap\b",
    },
    "enemycrashed": {
        "bumper": r"bumper",
        "fender": r"fender",
        "hood": r"\bhood\b|lost his head|lost the head",
        "trunk": r"trunk|\btruck lid|\blid\b",
        "door": r"\bdoor",
        "parts": r"lost (the |a |his |its )?(part|head|hood|fender|bumper)|coming (loose|apart|off)|debris|hanging off|about to fall off|lost its|fly off|flip right off|come and lose",
        # what state the part is in: still on the car but coming off (the panel is in mode 3) or off it (removed); a line that says both is neither
        "loose": r"hang|dangl|loose|flap|swing|about to (fall|drop|come)|barely|coming (off|apart)|falling off|drop off|any moment",
        "gone": r"fell off|fall off|just lost|lost (his|its|the|a)\b|came off|ripped|tore|knocked off|flew off|dropped (a|the)|(bumper|fender|hood|door|part).{0,30}on the road|detach|\bshed\b",
        "rail": r"\brail\b",
        "train": r"\btrain\b",
        "truck": r"\bsemi\b|\brig\b|1042 with",
        "minor": r"minor|scratch|no major",
        "major": r"heavily|major damage|hurting real|seriously|taking damage|taking major|cracked|one more hit",
        "station": r"gas station",  # (nothing of the game's)
        "crash": r"crashed|\bm\.?v\.?a|\bmba|took himself out|he's done|\bdone\b",
    },
    "rammed": {
        # the transcripts are speech recognition of the recordings, so the words come out mangled ("sides wide me" is a sideswipe,
        # "head to head" a head-on): the patterns take the ways the recogniser heard them
        "side": r"\bside\b|sideswip|swip(e|ing)|t-?bone|broadside|\bsides\b|beside",
        "rear": r"rear[- ]?end|from behind|\brear\b|back end|(bump|hit|hit in|into) (my|our) back\b|\bback major\b",
        "front": r"head[- ]?on|head[- ]?to[- ]?head|head off|front end|\bfront\b|windshield|\bhit (me|us) head\b",
    },
    # requests for help: units ("cover", "backup"), a roadblock ("block", "1073"), the helicopter (tagged "air" by AIR below), or a chase-up of an
    # earlier request ("status on my 1044", "what's the hold up on the rhinos"); a plain request for units is asked for without tags
    "requestbackup": {
        "roadblock": r"\bblock\b|\broad ?block|\brule block|\b10-?73\b|\b1073\b",
        "spikes": r"spike|1067|\bspac\b|strap|strip",
        "rhino": r"\b10[-.]?44\b|rhino",
        "status": r"\bstatus\b|\bupdate\b|what'?s (the|a) hold ?up|\bwhere'?s my\b|\bsit-?rap\b|\bc-?rep\b|what'?s the (lay|word|story)|\bhow long\b|\bany word\b|check out on",
    },
    # a unit that insists after a refusal: it wants units ("cover", "backup") or the roadblock (Cross's files are told apart by name below)
    "denybackupacknowledge": {
        "roadblock": r"\bblock\b|road ?block|low block|1073",
        "backup": (r"cover|units?|backup|reinforce", r"block|1073"),
    },
    # a unit goes in (the user's list of ten codes: 10-39 PIT, 10-45 ram). Rolling roadblocks (10-75), vehicle boxes (10-65) and chicanes (10-82) are
    # called for though the game's cops do none: the user wants them (2026-12-27), so they are not tagged
    "aggressive": {
        "fallback": (r"\b(fall|drop|hang) back\b|\bback off\b|\bhold (your |the )?positions?\b|\bhold on that\b|give (yourself|yourselves|me) (some )?room",
                     r"(not|don'?t|never) (fall|drop|hang|back)|\bmine\b|nail|\bspin|contact|\bram\b|disable|we're coming"),
        "again": (r"\b(go|going|do|doing|try|trying)\b.{0,15}\bagain\b|\bsame thing\b|\bagain on my\b|\breset and go\b|\bright back on\b|\bget back on\b", r"say again|repeat"),
        "strike": r"\b10[-.]?(39|45)\b|\bpit\b|\bram\b|\b(spin|bump|nail)\b|\bdisable\b|take (him|them|this guy) out|gonna hit",
    },
    "backupontheway": {"rhino": r"\b10[-.]?(44|34)|rhino|zulu"},
    "roadblockhit": {"spikes": r"spike|1067|\bstrip", "left": r"\bleft\b", "right": r"\bright\b", "middle": r"\bmiddle\b|\bcenter\b"},
    "roadblockmissed": {"spikes": r"spike|1067|\bstrip", "left": r"\bleft\b", "right": r"\bright\b", "middle": r"\bmiddle\b|\bcenter\b"},
}


# (voice, action) -> {tag: regular expression on the file name}: dispatch's lines of a level change are of three kinds: units are
# inbound (the temp_ lines), the level (copspeech.big60xx: "pursuit is now at condition five") and who commands now (big53xx: "federal
# agents are taking control"). The takeover chatter asks for them by tag; the plain level report asks for "level".
FILE_RULES = {
    # the helicopter's busting folder: temp to temp_part6 are brake lines (the first two transcripts are garbled; the "(2)" files are not)
    ("air", "busting"): {"brake": r"^temp(_part[2-6])?\.mp3$"},
    # the lines about the suspect on the brakes (reviewed by hand): the busting folders hold them among the "hold on / wait" lines, and
    # the copspeech numbers of the spin-stunt lines run in sixes (11111-11116: air, 11117-11122: cop7 ...). A spin line about the brakes stays a spin line too.
    ("cop1", "busting"): {"brake": r"^temp(_part(2|5|6))?\.mp3$"},
    ("cop2", "busting"): {"brake": r"^temp(_part(2|3|4|5))?\.mp3$"},
    ("cop3", "busting"): {"brake": r"^temp(_part(2|4|5|6))?\.mp3$"},
    ("cop4", "busting"): {"brake": r"^temp(_part(2|3|4|5|7))?\.mp3$"},
    ("cop5", "busting"): {"brake": r"^temp(_part(2|3|4|5|6))?\.mp3$"},
    ("cop6", "busting"): {"brake": r"^temp(_part(2|3|4|5|6))?\.mp3$"},
    ("fed2", "busting"): {"brake": r"^temp(_part(2))?\.mp3$"},
    ("air", "stuntspin"): {"brake": r"^copspeech\.big(11111|11112|11113|11114|11115|11116)\.mp3$"},
    ("cop7", "stuntspin"): {"brake": r"^copspeech\.big(11117|11118|11119|11120|11121|11122)\.mp3$"},
    ("cop8", "stuntspin"): {"brake": r"^copspeech\.big(11123|11124|11125|11126|11127|11128)\.mp3$"},
    ("cop9", "stuntspin"): {"brake": r"^copspeech\.big(11129|11130|11131|11132|11133|11134)\.mp3$"},
    ("cop10", "stuntspin"): {"brake": r"^copspeech\.big(11135|11136|11137|11138|11139|11140)\.mp3$"},
    ("cop11", "stuntspin"): {"brake": r"^copspeech\.big(11141|11142|11143|11144|11145|11146)\.mp3$"},
    ("cop12", "stuntspin"): {"brake": r"^copspeech\.big(11147|11148|11149|11150|11151|11152)\.mp3$"},
    ("cross", "stuntspin"): {"brake": r"^copspeech\.big(11153|11154|11155|11156|11157|11158|11159|11160|11161)\.mp3$"},
    ("dispatch", "heat3"): {"inbound": r"^temp", "level": r"^copspeech\.big60\d\d", "control": r"^copspeech\.big53\d\d"},
    ("dispatch", "heat5"): {"inbound": r"^temp", "level": r"^copspeech\.big60\d\d", "control": r"^copspeech\.big53\d\d"},
    # the helicopter's collision folder holds minor bumps (it carries on) and serious ones (it may have to put down): only the minor ones are asked for
    ("air", "hit"): {"minor": r"^(copspeech\.big(7087|7088|7092|7093|7094|7095|7173|7174)\.mp3|undercover1(_part(2|5|6|7|8|9|10))?\.mp3)$"},
    # Cross's answers to a denied request share one folder: 8232-8251 ask for backup, 8264-8281 for a roadblock; the last two
    # ("call me on the district", "call the other districts") fit either and are never asked for (tagged multi)
    # the speech recogniser heard "fast air" as "fast there" and "capac there": a federal officer asking the helicopter to look
    ("fed2", "losing"): {"air": r"^temp_part(7|2) \(4\)\.mp3$"},
    ("cross", "denybackupacknowledge"): {
        "backup": r"^copspeech\.big82(3\d|4\d|5[01])\.mp3$",
        "roadblock": r"^copspeech\.big82(6\d|7\d|80|81)\.mp3$",
        "multi": r"^copspeech\.big828[23]\.mp3$",
    },
}


# Lines that talk about more than one suspect or vehicle ("multiple parties", "suspects", "vehicles in view") in the actions where a
# unit speaks about THE suspect. Tagged "multi": the game has one suspect, so they are never asked for.
MULTI = r"\bmultiple\b|\bseveral\b|\bparties\b|\bsuspects\b|\bvehicles\b|\bcars\b|\bbunch of\b|\btwo (?:cars|vehicles|suspects|parties)\b"
MULTI_ACTIONS = (
    "trafficstopspeeding trafficstoprammed pursuitstartwanted pursuitstartranaway foundenemy rammed rammedenemy closetoenemy enemycrashed "
    "onscene responding aggressive passive losing busting bustevaded fine arrest identify lost"
).split()


# Lines that talk of the helicopter ("air support", "fast air", the chopper, the bird, aerial surveillance): tagged "air", asked for by
# the helicopter's own exchanges (the request for air support, dispatch's answer ...) and by nothing else.
AIR = (r"\bair (support|unit|one|two|cover|five|three)\b|\bfast air\b|\b(chopper|choppers|helicopter|helicopters|copter|eagle|bird|birds)\b"
       r"|\boverwatch\b|\baerial\b|\beye in the sky\b")


# Lines that name a spike strip ("10-67"), in any folder: said only when the roadblock has one. Not when dispatch has none to send.
SPIKES = r"\bspike|\b10-?67\b|\bspicers\b|\bspyco\b"
SPIKES_LATER = r"no spikes|working on (a|the) spike|extra 10-?67|with spikes at this time|difficulty"
SPIKES_ASKED = r"\b(get|need|request|throw|drop|lay|deployed?|give|set|gonna|start(ed)?)\b"


# Tags by copspeech number (the hand-made map of what each numbered file is: docs/copspeech-crossref.txt). Used for the numbered files of a folder;
# an unnumbered (temp) file falls back to the transcript rules. A tagged line is said only when a situation asks for its tag.
def _r(*spans):
    return [(a, b) for a, b in spans]


RANGE_RULES = {
    "pursuitstartwanted": {
        "reinit": _r((9606, 9685)),  # "found the suspect after he escaped, starting the pursuit again": only for a spotted reported vehicle
        "reported": _r((10699, 10742)),  # "a call reported a suspect": only for a spotted reported vehicle
    },
    "losing": {"evading": _r((11194, 11272))},  # "he is evading at high speed": not about losing him
    "losingupdate": {"trafficstop": _r((684, 723))},  # a quadrant update of a traffic stop
    # dispatch's 335 to 387 are the spike strips, by the side the strip is on (half of them the recogniser did not hear: "Spyco on the right")
    "roadblockdeployed": {"approach": _r((9253, 9313), (9430, 9449)), "spikes": _r((335, 387)), "left": _r((335, 353)), "middle": _r((354, 370)), "right": _r((371, 387))},  # "the suspect is approaching the roadblock": said by the chasers / the roadblock units
    "aggressive": {
        # the game has no smoke
        "spikes": _r((6351, 6359), (6651, 6666), (6713, 6728), (6769, 6784), (9742, 9757), (9814, 9829), (9886, 9901)),
    },
    "requestbackup": {"rhino": _r((2717, 2724), (2749, 2756), (2781, 2788), (2825, 2836), (2845, 2852), (2869, 2876), (2893, 2900), (2921, 2932))},
    "enemycrashed": {"idiot": _r((3497, 3500), (3535, 3538), (3573, 3576), (3607, 3610), (3628, 3629), (3662, 3665), (3698, 3701), (3744, 3749))},
    "rammed": {  # authoritative for the numbered files (the transcripts guess the side wrong now and then)
        "front": _r((7245, 7328)),  # head-on
        "rear": _r((7329, 7409)),
        "side": _r((7410, 7575)),  # side-swipe and T-bone
    },
}
# Lines the transcript rules do not tag as a part's state but that say it: there is no recording of a door or a trunk falling off, so the
# nearest ones stand in (a trunk "wide open" / "popped" / "blown open" is a trunk that has gone; "might blow out", "could fly off" is one that hangs).
EXTRA_TAGS = {
    "cop1/enemycrashed/temp_part13 (3).mp3": ("parts", "gone"),  # "His trunk is wide open."
    "cop1/enemycrashed/temp_part14 (3).mp3": ("parts", "gone"),  # "That trunk is wide open."
    "cop2/enemycrashed/temp_part15 (3).mp3": ("parts", "gone"),  # "trunk is pop."
    "fed1/enemycrashed/temp_part7 (3).mp3": ("parts", "gone"),  # "blown his trunk wide open"
    "fed2/enemycrashed/temp_part8 (3).mp3": ("parts", "gone"),  # "door is wide open"
    "cop3/enemycrashed/temp_part15 (3).mp3": ("parts", "loose"),  # "his trunk might blow out ... it's gonna bust open soon"
    "cop3/enemycrashed/temp_part16 (3).mp3": ("parts", "loose"),
    "fed1/enemycrashed/temp_part8 (3).mp3": ("loose",),  # "truck lid is broken, I think it could fly off"
}
AUTHORITATIVE = {"rammed"}  # the range tags replace the transcript's for a numbered file
# folders where the name rules and the transcript rules both apply
BOTH = {"busting", "stuntspin"}


def range_tags(action: str, name: str):
    m = re.fullmatch(r"copspeech\.big(\d+)\.mp3", name)
    if not m:
        return None
    n = int(m.group(1))
    return [t for t, spans in RANGE_RULES.get(action, {}).items() if any(a <= n <= b for a, b in spans)]


def matches(rx, text: str) -> bool:
    """A rule is a regular expression, or (the words that make the tag, the words that rule it out)."""
    if isinstance(rx, tuple):
        return bool(re.search(rx[0], text, re.I)) and not re.search(rx[1], text, re.I)
    return bool(re.search(rx, text, re.I))


def transcripts(folder: Path) -> dict[str, str]:
    """The transcripts written down by ear (research/*-transcript-user.txt, "uvsub.<game>.<voice>.<action>.<file>=<words>" a line): they
    stand in for the recogniser's, which hears "tail him" as "tell them"."""
    out = {}
    for path in sorted(folder.glob("*-transcript-user.txt")):
        for line in path.read_text(encoding="utf-8").splitlines():
            key, _, words = line.strip().partition("=")
            parts = key.split(".")
            if words and len(parts) >= 5:
                out[f"{parts[2]}/{parts[3]}/{'.'.join(parts[4:])}.mp3"] = words
    return out


WIPED = r"\bknock|only unit left|ground their ground units"
ALONE = r"\bon my own\b|\ball by myself\b"
# Never true in the game, which has one suspect: their files are listed in lines_skip.txt, which goes with the scanner (names only, no words),
# for a player who has the recordings but no transcripts.
SKIP = r"\bmultiple (suspect |target )?(vehicles|suspects|targets)\b|\bboth (vehicles|suspects)\b"


def main() -> None:
    index = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "lines_index.jsonl"
    out = HERE / "lines_tags.json"
    by_hand = transcripts(HERE / "research")
    tags: dict[str, list[str]] = {}
    counts: dict[str, int] = {}
    skip: list[str] = []
    for line in index.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        voice, action, name = (row["f"].split("/") + ["", "", ""])[:3]
        row["t"] = by_hand.get(row["f"], row.get("t", ""))
        if re.search(SKIP, row["t"], re.I):
            skip.append(row["f"])
        rules = {} if (voice, action) in FILE_RULES and action not in BOTH else RULES.get(action, {})  # (a voice whose files are told apart by name is not read twice)
        ranged = range_tags(action, name) if action in RANGE_RULES else None
        found = [] if ranged and (action in AUTHORITATIVE or "left" in ranged or "middle" in ranged or "right" in ranged) else [t for t, rx in rules.items() if matches(rx, row.get("t", ""))]
        found += ranged or []
        found += [t for t, rx in FILE_RULES.get((voice, action), {}).items() if re.search(rx, name)]
        found += [t for t in EXTRA_TAGS.get(row["f"], ()) if t not in found]
        if re.search(SPIKES, row.get("t", ""), re.I):
            found += [t for t in ("spikes",) if t not in found]
            if re.search(SPIKES_LATER, row.get("t", ""), re.I):
                found.append("multi")
            elif action == "roadblockdeployed" and voice != "dispatch" and "approach" not in found and re.search(SPIKES_ASKED, row.get("t", ""), re.I):
                found += [t for t in ("request",) if t not in found]
        if voice != "air" and re.search(AIR, row.get("t", ""), re.I):
            found.append("air")
        if action in MULTI_ACTIONS and re.search(MULTI, row.get("t", ""), re.I):
            found.append("multi")
        if action == "requestbackup" and not found:  # "he knocked everyone out" after several takedowns, "I'm on my own" for one unit
            found = ["wiped"] if re.search(WIPED, row.get("t", ""), re.I) else ["alone"] if re.search(ALONE, row.get("t", ""), re.I) else []
        if "status" in found:  # a chase-up of an earlier request: of a roadblock, of the helicopter, of units
            kind = "roadblock" if "roadblock" in found else "air" if "air" in found else "units"
            found = [t for t in found if t not in ("status", "roadblock", "air", "rhino")] + ["status_" + kind]
        if found:
            tags[row["f"]] = found
            for t in found:
                counts[f"{action}:{t}"] = counts.get(f"{action}:{t}", 0) + 1
    out.write_text(json.dumps(tags, indent=0), encoding="utf-8")
    (HERE / "lines_skip.txt").write_text("# Lines that are never played: tools/tag_lines.py, SKIP\n" + "".join(f"{f}\n" for f in sorted(skip)), encoding="utf-8", newline="\n")
    print(len(skip), "skipped lines")
    print(len(tags), "tagged lines", dict(sorted(counts.items())))


if __name__ == "__main__":
    main()
