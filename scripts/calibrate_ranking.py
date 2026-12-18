"""Check the photo and video ranking against YOUR photos, and suggest better thresholds.

    uv run python scripts/calibrate_ranking.py ~/Pictures/sample-200
    uv run python scripts/calibrate_ranking.py ~/Pictures/sample-200 --labels ~/labels.csv

What it does (nothing in your folder is changed; all results go to a separate report folder):
  1. reads and measures every photo (and video, when ffmpeg is installed) with the toolkit's own scoring;
  2. writes photos.csv and videos.csv with every score and the raw measurements;
  3. writes summary.md: how the scores are spread, which thresholds look right for your photos, and lists of
     photos to open and judge with your own eyes (best, worst, "eyes closed" candidates, shaky videos);
  4. with --labels, compares the ranking with your own opinion (see docs/CALIBRATION.md).

labels.csv has two columns, with a header line:   file,label
where file is a file name (or the end of its path) and label is good, ok or bad. 30 to 60 labelled files are enough.
Easier: --labels can also be a folder with sub-folders named good, ok and bad holding COPIES of your files
(only the file names are used).
The optional models (CLIP, aesthetic head, face model) are used when their PHOTOS_TOOLKIT_* variables are set.
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import sys
from pathlib import Path

DEFAULT_OUT = Path("~/photos-toolkit-calibration")
GOALS = ("post_online", "keep_memories", "technical_only")
LABEL_VALUE = {"good": 2, "ok": 1, "bad": 0}


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    k = (len(ordered) - 1) * p / 100
    low, high = int(k), min(int(k) + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (k - low)


def spread(values: list[float]) -> str:
    if not values:
        return "no data"
    cuts = [percentile(values, p) for p in (5, 25, 50, 75, 95)]
    return "p5 %.2f | p25 %.2f | median %.2f | p75 %.2f | p95 %.2f   (n=%d)" % (*cuts, len(values))


def read_labels(path: Path) -> dict[str, int]:
    """From a CSV (file,label), or from a folder holding sub-folders named good / ok / bad with COPIES of your files."""
    labels: dict[str, int] = {}
    if path.is_dir():
        for name, value in LABEL_VALUE.items():
            for item in (path / name).rglob("*") if (path / name).is_dir() else []:
                if item.is_file() and not item.name.startswith("."):
                    labels[item.name] = value
        return labels
    with path.open(newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            name = (row.get("file") or "").strip()
            label = (row.get("label") or "").strip().lower()
            if name and label in LABEL_VALUE:
                labels[name.replace("\\", "/")] = LABEL_VALUE[label]
    return labels


def match_label(labels: dict[str, int], path: str) -> int | None:
    path = path.replace("\\", "/")
    for name, value in labels.items():
        if path == name or path.endswith("/" + name.lstrip("/")):
            return value
    return None


def agreement(rows: list[tuple[float, int]]) -> dict[str, float | None]:
    """How well the scores agree with the labels: share of good>bad pairs ranked right, and the top/bottom third."""
    good = [s for s, v in rows if v == 2]
    bad = [s for s, v in rows if v == 0]
    pairs = [(g, b) for g in good for b in bad]
    right = sum(1.0 if g > b else 0.5 if g == b else 0.0 for g, b in pairs) / len(pairs) if pairs else None
    ordered = sorted(rows, key=lambda r: -r[0])
    third = max(len(ordered) // 3, 1)
    top, bottom = ordered[:third], ordered[-third:]
    return {"pairs_right": right,
            "good_in_top_third": sum(v == 2 for _, v in top) / len(top) if top else None,
            "bad_in_bottom_third": sum(v == 0 for _, v in bottom) / len(bottom) if bottom else None}


def pct(value: float | None) -> str:
    return "n/a (need both good and bad labels)" if value is None else f"{value * 100:.0f}%"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path, help="folder of your own photos (and videos)")
    parser.add_argument("--labels", type=Path, help="CSV with columns file,label (good / ok / bad), or a folder with good/ok/bad sub-folders")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="report folder (default ~/photos-toolkit-calibration)")
    parser.add_argument("--no-videos", action="store_true", help="photos only")
    args = parser.parse_args()

    folder = args.folder.expanduser().resolve()
    out = args.out.expanduser().resolve()
    if not folder.is_dir():
        print(f"Folder not found: {folder}")
        return 2
    if out == folder or folder in out.parents or out in folder.parents:
        print("The report folder must be separate from the photo folder (not inside it, and not around it).")
        return 2
    out.mkdir(parents=True, exist_ok=True)

    from photos_toolkit_mcp_server.core.config import Settings
    real = Settings.from_env()                              # where YOUR model files are, before the data folder is switched
    for variable, path in (("CLIP_MODEL", real.clip_model_path), ("FACE_MODEL", real.face_model_path),
                           ("AESTHETIC_MODEL", real.aesthetic_head_path)):
        if f"PHOTOS_TOOLKIT_{variable}" not in os.environ and path.is_file():
            os.environ[f"PHOTOS_TOOLKIT_{variable}"] = str(path)
    work = out / "_work"                                   # the toolkit's own data for this check; safe to delete
    os.environ["PHOTOS_TOOLKIT_DATA_DIR"] = str(work)
    for name in ("CACHE_DIR", "LOG_DIR", "REPORTS_DIR", "ALBUMS_DIR", "CROPS_DIR", "CONVERTED_DIR", "COMPRESSED_DIR", "BEST_DIR"):
        os.environ.pop(f"PHOTOS_TOOLKIT_{name}", None)

    from photos_toolkit_mcp_server.core import aesthetic as aesthetic_runtime
    from photos_toolkit_mcp_server.core import faces as face_runtime
    from photos_toolkit_mcp_server.core.config import get_settings
    from photos_toolkit_mcp_server.core.context import AppContext
    from photos_toolkit_mcp_server.core.db import Database
    from photos_toolkit_mcp_server.features.library.scanner import run_scan
    from photos_toolkit_mcp_server.features.rank import scoring, service, video_service

    get_settings.cache_clear()                              # read the data folder chosen above, not an earlier one
    settings = get_settings()
    settings.ensure_dirs()
    db = Database(settings.db_path)
    db.initialize()
    ctx = AppContext(settings=settings, db=db, logger=logging.getLogger("photos_toolkit.calibrate"))
    labels = read_labels(args.labels.expanduser()) if args.labels else {}

    def progress(done: int, total: int, message: str) -> None:
        print(f"\r  {message} {done}/{total}      ", end="", flush=True)

    print(f"Reading {folder} ...")
    run_scan(ctx, str(folder), progress=progress)
    print("\nMeasuring photos (the first run takes a while; later runs reuse the saved measurements) ...")
    service.analyze_photos(ctx, str(folder), progress=progress)
    print()
    ready_faces, why_faces = face_runtime.availability(settings)
    ready_aes, why_aes = aesthetic_runtime.availability(settings)

    ranked = {goal: service.best_photos(ctx, str(folder), goal=goal, limit=100000, measure_first=False) for goal in GOALS}
    photos = ranked["post_online"].photos

    raw_aes: dict[int, float] = {}
    blinks: dict[int, list[float]] = {}
    with db.session() as conn:
        for row in conn.execute("SELECT photo_id, layer, metrics FROM photo_quality WHERE layer IN ('aesthetic', 'people')"):
            metrics = json.loads(row["metrics"])
            if row["layer"] == "aesthetic" and "raw" in metrics:
                raw_aes[row["photo_id"]] = metrics["raw"]
            elif row["layer"] == "people":
                blinks[row["photo_id"]] = [f["blink"] for f in metrics.get("faces", []) if "blink" in f]

    with (out / "photos.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["path", "score_post_online", "score_keep_memories", "score_technical_only", "technical", "composition",
                         "crop_fit", "people", "aesthetic", "aesthetic_raw", "max_blink", "faces", "utility", "flags", "my_label"])
        by_goal = {g: {p.photo_id: p.score for p in ranked[g].photos} for g in GOALS}
        for p in photos:
            label = match_label(labels, p.path)
            writer.writerow([p.path, p.score, by_goal["keep_memories"].get(p.photo_id), by_goal["technical_only"].get(p.photo_id),
                             p.technical_score, p.composition_score, p.crop_fit, p.people_score, p.aesthetic_score,
                             raw_aes.get(p.photo_id), max(blinks.get(p.photo_id) or [""]), p.faces, p.utility, "; ".join(p.flags),
                             {2: "good", 1: "ok", 0: "bad"}.get(label, "")])

    videos = []
    video_note = ""
    if args.no_videos:
        video_note = "Videos were left out (--no-videos)."
    else:
        try:
            print("Measuring videos ...")
            video_service.analyze_videos(ctx, [str(folder)], progress=progress)
            print()
            videos = video_service.best_videos(ctx, [str(folder)], limit=100000, measure_first=False).videos
        except Exception as exc:  # noqa: BLE001 - a missing ffmpeg etc. must not stop the photo report
            video_note = f"Videos could not be measured: {exc}"
    if videos:
        with (out / "videos.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["path", "score", "technical", "composition", "shake", "duration_s", "best_moment_s", "flags", "my_label"])
            for v in videos:
                label = match_label(labels, v.path)
                writer.writerow([v.path, v.score, v.technical_score, v.composition_score, v.shake, round(v.duration, 1),
                                 round(v.best_frame_seconds, 1), "; ".join(v.flags), {2: "good", 1: "ok", 0: "bad"}.get(label, "")])

    # ---------------- summary.md ----------------
    lines = ["# Ranking check on your photos", "", f"Folder: `{folder}`", f"Photos measured: {len(photos)}   Videos measured: {len(videos)}", ""]
    lines += ["## Which parts were used", "",
              f"- Learned looks score (CLIP + aesthetic head): {'on' if ready_aes else 'OFF - ' + why_aes}",
              f"- People layer (face model): {'on' if ready_faces else 'OFF - ' + why_faces}", ""]
    lines += ["## How the scores are spread (post online goal)", "",
              f"- Final score: {spread([p.score for p in photos])}",
              f"- Technical:   {spread([p.technical_score for p in photos])}",
              f"- Composition: {spread([p.composition_score for p in photos])}", ""]
    if len(photos) >= 20 and max(p.score for p in photos) - min(p.score for p in photos) < 25:
        lines += ["> The scores are bunched together (less than 25 points between best and worst). Ranking order may still be right, "
                  "but check the lists below; if it is not, tell me and we retune the weights.", ""]
    flag_counts: dict[str, int] = {}
    for p in photos:
        for f in p.flags:
            flag_counts[f] = flag_counts.get(f, 0) + 1
    if photos:
        lines += ["## How often each problem label appears", ""]
        lines += [f"- {name}: {count} photos ({count * 100 // len(photos)}%)" for name, count in sorted(flag_counts.items(), key=lambda kv: -kv[1])] or ["- none"]
        lines += ["", "A label on more than about 30% of a normal folder, or on almost none of your obviously bad photos, means its threshold needs a look.", ""]

    raws = list(raw_aes.values())
    lines += ["## Learned looks score: thresholds", ""]
    if raws:
        low, high = percentile(raws, 10), percentile(raws, 90)
        lines += [f"- Raw head scores: {spread(raws)}",
                  f"- Now: AES_LOW = {scoring.AES_LOW}, AES_HIGH = {scoring.AES_HIGH} (the raw scores that become 0 and 100). "
                  f"Suggested from your photos: AES_LOW = {low:.1f}, AES_HIGH = {high:.1f}" +
                  ("" if high - low >= 0.8 else "  (very narrow: your photos look alike to the model, keep the current values)"),
                  "- With 20 or more photos in a folder, most of this score is relative to the rest of the folder, so these two numbers "
                  "mainly matter for small folders. Change them in `features/rank/scoring.py` only if the suggestion is clearly different.", ""]
    else:
        lines += ["- Not measured (models not set up). Set PHOTOS_TOOLKIT_CLIP_MODEL and PHOTOS_TOOLKIT_AESTHETIC_MODEL and run again.", ""]

    all_blinks = [(max(b), pid) for pid, b in blinks.items() if b]
    lines += ["## People layer: eyes", ""]
    if all_blinks:
        values = [v for v, _ in all_blinks]
        closed = sum(v >= scoring.EYES_CLOSED_BLINK for v in values)
        lines += [f"- Strongest blink value per photo: {spread(values)}",
                  f"- Photos with a face scored as eyes closed (>= {scoring.EYES_CLOSED_BLINK}): {closed} of {len(values)}. "
                  "A normal set of photos has a few percent, not a quarter.",
                  f"- Now: eyes open below {scoring.EYES_OPEN_BLINK}, closed above {scoring.EYES_CLOSED_BLINK}.", "",
                  "Open these 12 photos. Count how many really have closed eyes:", ""]
        names = {p.photo_id: p.path for p in photos}
        lines += [f"- {v:.2f}  `{names.get(pid, pid)}`" for v, pid in sorted(all_blinks, reverse=True)[:12]]
        lines += ["", "If most are NOT closed eyes, raise EYES_CLOSED_BLINK (e.g. to 0.8). If real blinks are missing from this list, lower it.", ""]
    else:
        lines += ["- No faces measured (face model not set up, or no faces).", ""]

    lines += ["## Videos", ""]
    if videos:
        shakes = [v.shake for v in videos if v.shake is not None]
        lines += [f"- Camera shake (percent of width per frame): {spread(shakes)}",
                  f"- Now: no penalty below {scoring_shake()[0]}, full penalty above {scoring_shake()[1]}.",
                  "- Open the 5 shakiest and 5 steadiest clips below. If a clip you call steady is penalised, raise SHAKE_FREE; if a shaky one is "
                  "not, lower SHAKE_BAD (`features/rank/video_scoring.py`).", "",
                  "Shakiest:", ""]
        lines += [f"- {v.shake:.2f}  score {v.score:.0f}  `{v.path}`" for v in sorted((v for v in videos if v.shake is not None), key=lambda v: -v.shake)[:5]]
        lines += ["", "Steadiest:", ""]
        lines += [f"- {v.shake:.2f}  score {v.score:.0f}  `{v.path}`" for v in sorted((v for v in videos if v.shake is not None), key=lambda v: v.shake)[:5]]
        lines.append("")
    else:
        lines += [f"- {video_note or 'No videos in this folder.'}", ""]

    lines += ["## Look at these with your own eyes", "", "Best 10 (do you agree they are the strongest?):", ""]
    lines += [f"- {p.score:.0f}  `{p.path}`" for p in photos[:10]]
    lines += ["", "Worst 10 (are they really the weakest, or is something wrongly punished?):", ""]
    lines += [f"- {p.score:.0f}  `{p.path}`  {'; '.join(p.flags)}" for p in photos[-10:][::-1]]
    lines.append("")

    if labels:
        lines += ["## Agreement with your own labels", ""]
        for goal in GOALS:
            rows = [(p.score, v) for p in ranked[goal].photos if (v := match_label(labels, p.path)) is not None]
            if len(rows) < 6:
                lines.append(f"- {goal}: only {len(rows)} labelled photos matched; label more.")
                continue
            a = agreement(rows)
            lines.append(f"- **{goal}** ({len(rows)} labelled): a good photo outscores a bad one in {pct(a['pairs_right'])} of pairs; "
                         f"{pct(a['good_in_top_third'])} of the top third are 'good'; {pct(a['bad_in_bottom_third'])} of the bottom third are 'bad'.")
        lines += ["", "Aim for 80% or more of pairs. Below 65%: send me photos.csv and the labels and we change the weights.", ""]
        vrows = [(v.score, lab) for v in videos if (lab := match_label(labels, v.path)) is not None]
        if len(vrows) >= 6:
            a = agreement(vrows)
            lines += [f"- **videos** ({len(vrows)} labelled): good beats bad in {pct(a['pairs_right'])} of pairs.", ""]
    elif photos:
        lines += ["## Agreement with your own labels", "", "Not checked: run again with `--labels labels.csv` (see docs/CALIBRATION.md).", ""]

    (out / "summary.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"Done. Open {out / 'summary.md'}")
    print(f"      Details: {out / 'photos.csv'}" + (f" and {out / 'videos.csv'}" if videos else ""))
    return 0


def scoring_shake() -> tuple[float, float]:
    from photos_toolkit_mcp_server.features.rank import video_scoring
    return video_scoring.SHAKE_FREE, video_scoring.SHAKE_BAD


if __name__ == "__main__":
    sys.exit(main())
