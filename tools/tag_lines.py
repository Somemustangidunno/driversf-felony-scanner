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

RIGHT = r"(?<!all )(?<!that's )(?<!you're )right(?! now| through| to| at| here| away| there| in| behind| on| after| into| ahead)"

# action -> {tag: regular expression on the transcript}
RULES = {
    "roadblockdeployed": {
        "spikes": r"spike|1067|\bstrip",
        "request": r"request|\b10-?73\b|\bget a (block|roadblock)\b|\bneed a (block|roadblock)\b|set (one )?up|\bsend (a )?(block|roadblock)\b",
        "left": r"\bleft\b",
        "right": r"\bright\b",
        "middle": r"\bmiddle\b|\bcenter\b|\bcentre\b|\bcenter\b|\bgap\b",
    },
    "roadblockhit": {"spikes": r"spike|1067|\bstrip", "left": r"\bleft\b", "right": r"\bright\b", "middle": r"\bmiddle\b|\bcenter\b"},
    "roadblockmissed": {"spikes": r"spike|1067|\bstrip", "left": r"\bleft\b", "right": r"\bright\b", "middle": r"\bmiddle\b|\bcenter\b"},
}


def main() -> None:
    index = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "lines_index.jsonl"
    out = HERE / "lines_tags.json"
    tags: dict[str, list[str]] = {}
    counts: dict[str, int] = {}
    for line in index.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        action = row["f"].split("/")[1]
        found = [t for t, rx in RULES.get(action, {}).items() if re.search(rx, row.get("t", ""), re.I)]
        if found:
            tags[row["f"]] = found
            for t in found:
                counts[f"{action}:{t}"] = counts.get(f"{action}:{t}", 0) + 1
    out.write_text(json.dumps(tags, indent=0), encoding="utf-8")
    print(len(tags), "tagged lines", dict(sorted(counts.items())))


if __name__ == "__main__":
    main()
