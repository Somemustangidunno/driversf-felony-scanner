#!/usr/bin/env python3
"""Transcribe the radio clips the scanner can play, so lines can be filtered by what they say.

    python tools/index_lines.py --jobs 5            # writes lines_index.jsonl next to scanner.py (resumes if stopped)

Needs `pip install faster-whisper numpy` (a separate environment is fine) and `ffmpeg` on the PATH. The index is a transcript
of someone else's recordings: it stays on your machine (it is git-ignored) and the scanner reads it only to leave out the
lines whose text holds a word of `line_blacklist_words` in config.json (air support, spike strips ...).
"""

from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
AUDIO = (".mp3", ".wav")


def actions_used(actions_file: str | None) -> list[str]:
    """The action folders to index: a JSON list, or scanner.ACTIONS (every action folder the scanner can ask for)."""
    if actions_file:
        return json.loads(Path(actions_file).read_text(encoding="utf-8"))
    sys.path.insert(0, str(HERE))
    import scanner

    return sorted(scanner.ACTIONS)


_model = None


def _init(model_name: str, threads: int):
    global _model
    from faster_whisper import WhisperModel

    _model = WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=threads)


def _transcribe(path: str) -> tuple[str, str]:
    import numpy as np

    raw = subprocess.run(["ffmpeg", "-v", "quiet", "-i", path, "-f", "f32le", "-ac", "1", "-ar", "16000", "-"], capture_output=True).stdout
    audio = np.frombuffer(raw, dtype=np.float32)
    if not len(audio):
        return path, ""
    segs, _ = _model.transcribe(audio, language="en", beam_size=1, vad_filter=False, condition_on_previous_text=False)
    return path, " ".join(s.text.strip() for s in segs)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(HERE / "config.json"))
    ap.add_argument("--out", default=str(HERE / "lines_index.jsonl"))
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--threads", type=int, default=2, help="threads per worker")
    ap.add_argument("--model", default="base.en")
    ap.add_argument("--actions-file", help="a JSON list of action folders (default: scanner.ACTIONS)")
    ap.add_argument("--skip", nargs="*", default=["air", "misc", "rhino"], help="profile folders to leave out")
    args = ap.parse_args()
    root = Path(json.loads(Path(args.config).read_text(encoding="utf-8"))["chatter_root"])
    done = set()
    out = Path(args.out)
    if out.exists():
        for line in out.read_text(encoding="utf-8").splitlines():
            try:
                done.add(json.loads(line)["f"])
            except (ValueError, KeyError):
                pass
    todo = []
    acts = actions_used(args.actions_file)
    for prof in sorted(os.listdir(root)):
        if prof in args.skip or not (root / prof).is_dir():
            continue
        for a in acts:
            d = root / prof / a
            if d.is_dir():
                for f in sorted(os.listdir(d)):
                    key = f"{prof}/{a}/{f}"
                    if f.lower().endswith(AUDIO) and key not in done:
                        todo.append((key, str(d / f)))
    print(f"{len(done)} done, {len(todo)} to transcribe with {args.jobs} workers", flush=True)
    start, n = time.time(), 0
    with mp.Pool(args.jobs, initializer=_init, initargs=(args.model, args.threads)) as pool, out.open("a", encoding="utf-8") as fh:
        paths = {p: k for k, p in todo}
        for path, text in pool.imap_unordered(_transcribe, [p for _, p in todo], chunksize=8):
            fh.write(json.dumps({"f": paths[path], "t": text}, ensure_ascii=False) + "\n")
            n += 1
            if n % 200 == 0:
                fh.flush()
                rate = n / (time.time() - start)
                print(f"{n}/{len(todo)}  {rate:.1f} clips/s  about {(len(todo) - n) / rate / 60:.0f} min left", flush=True)
    print("done", flush=True)


if __name__ == "__main__":
    mp.freeze_support()
    main()
