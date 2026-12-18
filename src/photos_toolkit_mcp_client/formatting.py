"""Turn tool results into short, readable text for the console."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

THUMB_PLACEHOLDER = "[thumbnail omitted]"


def human_bytes(n: float) -> str:
    value = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if abs(value) < 1024:
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def strip_thumbnails(value: Any) -> Any:
    """Replace base64 pictures (huge) with a placeholder, anywhere in a result."""
    if isinstance(value, dict):
        return {k: (THUMB_PLACEHOLDER if k == "thumbnail" and v else strip_thumbnails(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [strip_thumbnails(v) for v in value]
    if isinstance(value, str) and value.startswith("data:image/"):
        return THUMB_PLACEHOLDER
    return value


def to_json(data: dict) -> str:
    return json.dumps(strip_thumbnails(data), indent=2, ensure_ascii=False)


def _notes(data: dict) -> list[str]:
    notes = data.get("notes") or []
    return ["", "Notes:", *[f"  - {n}" for n in notes]] if notes else []


def _group_lines(g: dict) -> list[str]:
    kind = "exact copies" if g["match_type"] == "exact" else "look alike"
    extra = "  [Takeout album copies]" if g.get("album_copy") else ""
    lines = [f"Group {g['group_id']}: {g['member_count']} photos, {kind}, score {g['score']:.2f}, "
             f"{g['reclaimable_files']} file(s) / {human_bytes(g['reclaimable_bytes'])} could go{extra}"]
    for m in g["members"]:
        mark = "KEEP" if m["is_keeper"] else "    "
        lines.append(f"   {mark}  {m['file_name']}  {m['width']}x{m['height']}  {human_bytes(m['size'])}"
                     f"  (distance {m['distance_to_keeper']})"
                     + (f"  [turn {m['rotation_degrees']} degrees counter-clockwise to match]"
                        if m.get("rotation_degrees") else ""))
        lines.append(f"         {m['path']}")
    return lines


def _setup(d: dict) -> list[str]:
    lines = [d["summary"], ""]
    lines += [f"  [{c['status']}] {c['name']}: {c['detail']}" for c in d["checks"]]
    return lines


def _bootstrap(d: dict) -> list[str]:
    return d["actions"] or ["Everything already exists. Nothing to do."]


def _scan(d: dict) -> list[str]:
    lines = [f"Folder: {d['folder']}  (read as: {d['source']})",
             f"Found {d['images_found']} photo(s): {d['scanned']} read, {d['skipped_cached']} already known, "
             f"{d['failed']} failed, in {d['elapsed_seconds']}s."]
    if d["removed_from_index"]:
        lines.append(f"{d['removed_from_index']} photo(s) that no longer exist were removed from the index.")
    lines += [f"  warning: {w}" for w in d["warnings"]]
    return lines


def _rehash(d: dict) -> list[str]:
    lines = [f"{d['updated']} photo(s) got rotation fingerprints ({d['remaining']} still without), "
             f"in {d['elapsed_seconds']}s."]
    if d["skipped_changed"]:
        lines.append(f"{d['skipped_changed']} changed on disk since the scan and were skipped.")
    lines += [f"  warning: {w}" for w in d["warnings"]]
    return lines


def _status(d: dict) -> list[str]:
    if not d["total_photos"]:
        return ["The index is empty. Run: scan FOLDER"]
    lines = [f"{d['total_photos']} photos, {human_bytes(d['total_size_bytes'])} in total.",
             "Formats: " + ", ".join(f"{k} {v}" for k, v in d["formats"].items())]
    if d.get("earliest_taken_at"):
        lines.append(f"Dates: {d['earliest_taken_at'][:10]} to {d['latest_taken_at'][:10]}")
    if d.get("last_scan_folder"):
        lines.append(f"Last scan: {d['last_scan_folder']} ({d.get('last_scan_at', '')})")
    return lines


def _find(d: dict) -> list[str]:
    lines = [d["message"],
             f"{d['groups_total']} group(s): {d['exact_groups']} exact, {d['similar_groups']} similar. "
             f"{d['reclaimable_files']} file(s) / {human_bytes(d['reclaimable_bytes'])} could go (nothing is deleted).", ""]
    for g in d["groups"]:
        lines += _group_lines(g) + [""]
    if d["groups_total"] > d["groups_returned"]:
        lines.append(f"Showing {d['groups_returned']} of {d['groups_total']}. Use: groups --offset {d['groups_returned']}")
    return lines


def _groups(d: dict) -> list[str]:
    if not d["groups"]:
        return [f"No groups to show (total {d['groups_total']})."]
    first = d["offset"] + 1
    lines = [f"Groups {first}-{d['offset'] + d['groups_returned']} of {d['groups_total']}", ""]
    for g in d["groups"]:
        lines += _group_lines(g) + [""]
    return lines


def _clip_check(d: dict) -> list[str]:
    runtime = f"onnxruntime {d['runtime_version']}" if d["runtime_installed"] else "onnxruntime NOT installed"
    lines = [("CLIP is ready." if d["ready"] else "CLIP is not ready yet."), f"  runtime: {runtime}",
             f"  model file: {d['model_path']}  (from {d['model_source']}; "
             f"{'found, ' + human_bytes(d['model_size_bytes']) if d['model_found'] else 'not found'})"]
    if d["ready"]:
        lines += [f"  picture size: {d['picture_size']}x{d['picture_size']}, {d['embedding_size']} numbers per photo",
                  f"  model id: {d['model_key']}  (input '{d['input_name']}', output '{d['output_name']}')"]
    if d.get("problem"):
        lines += ["", "Problem: " + d["problem"]]
    return lines


def _preview(d: dict) -> list[str]:
    lines = [f"Group {d['group_id']}: {d['member_count']} photos, score {d['score']:.2f}"]
    for m in d["members"]:
        mark = "KEEP" if m["is_keeper"] else "    "
        thumb = "thumbnail ok" if m.get("thumbnail") else m.get("thumbnail_error") or "no thumbnail"
        turn = f"  [turn {m['rotation_degrees']} degrees counter-clockwise to match]" if m.get("rotation_degrees") else ""
        lines.append(f"   {mark}  {m['file_name']}  {m['width']}x{m['height']}  {human_bytes(m['size'])}  [{thumb}]{turn}")
    return lines


def _savings(d: dict) -> list[str]:
    return [f"{d['files_removable']} file(s) could go, freeing {d['readable']}.",
            f"  exact: {d['exact']['files']} file(s) in {d['exact']['groups']} group(s)",
            f"  similar: {d['similar']['files']} file(s) in {d['similar']['groups']} group(s)"]


def _suggest(d: dict) -> list[str]:
    lines = [f"{d['albums_total']} album(s) could be made in {d['output_dir']}", ""]
    lines += [f"  {a['album_name']}  ({a['photo_count']} photos)" for a in d["albums"]]
    return lines


def _create(d: dict) -> list[str]:
    where = d["output_dir"]
    if d["dry_run"]:
        new = sum(m["status"] == "new" for a in d["albums"] for m in a["members"])
        lines = [f"PLAN (nothing created yet): {d['albums_planned']} album folder(s) in {where}", ""]
        lines += [f"  {a['album_name']}  ({a['photo_count']} photos)" for a in d["albums"]]
        lines.append(f"\n{new} new file(s) would be created (shown albums only).")
        return lines
    methods = ", ".join(f"{k} {v}" for k, v in d["created_by_method"].items()) or "none"
    lines = [f"Created {d['files_created']} file(s) in {d['albums_created']} album folder(s) under {where} ({methods})."]
    if d["files_already_there"]:
        lines.append(f"{d['files_already_there']} were already there.")
    if d["files_missing"]:
        lines.append(f"{d['files_missing']} original(s) could not be found and were skipped.")
    lines += [f"  failed: {f}" for f in d["failures"]]
    return lines


def _report(d: dict) -> list[str]:
    return [f"Report written: {d['path']}",
            f"{d['groups_exported']} of {d['groups_total']} group(s), {d['files_removable']} file(s) / "
            f"{d['readable']} could go. File size {human_bytes(d['file_bytes'])}."]


def _crop_text(c: dict, width: int) -> str:
    sides = "" if c["left"] == 0 and c["right"] == width else f", columns {c['left']}-{c['right']}"
    return f"rows {c['top']}-{c['bottom']}{sides}"


def _find_screenshots(d: dict) -> list[str]:
    lines = [d["message"], ""]
    for p in d["proposals_shown"]:
        mark = "sure " if p["confidence"] == "sure" else "CHECK"
        first = p["candidates"][0]
        lines.append(f"id {p['proposal_id']}  {mark}  {p['name']}  {p['image_width']}x{p['image_height']}  "
                     f"crop {_crop_text(first, p['image_width'])}  (cuts away {p['removed_fraction']:.0%})")
        for number, alt in enumerate(p["candidates"][1:], start=2):
            lines.append(f"         alternative #{number}: {_crop_text(alt, p['image_width'])}")
        lines.append(f"         {p['path']}")
    if d["truncated"]:
        lines.append(f"Showing {d['shown']} of {d['proposals']}. Use --max-shown to see more.")
    if d["proposals"]:
        lines += ["", "Next: 'review' to look at them one by one, or 'approve --all-sure' to approve the sure ones.",
                  "The number after 'id' is what you use in approve, reject and crop-preview. It changes every search."]
    return lines


def _proposal_line(p: dict) -> list[str]:
    mark = "sure " if p["confidence"] == "sure" else "CHECK"
    box = p["box"]
    rows = f"rows {box[1]}-{box[3]}" + ("" if box[0] == 0 and box[2] == p["image_width"] else f", columns {box[0]}-{box[2]}")
    cut = 1 - (box[2] - box[0]) * (box[3] - box[1]) / (p["image_width"] * p["image_height"])
    lines = [f"id {p['proposal_id']}  {p['status']:<8} {mark}  {p['name']}  {p['image_width']}x{p['image_height']}  "
             f"crop {rows}  (cuts away {cut:.0%}){'  YOUR BOX' if p['box_adjusted'] else ''}"]
    if p["status"] != "applied" and len(p["candidates"]) > 1:
        lines.append(f"         {len(p['candidates']) - 1} alternative(s): use --candidate 2 and up")
    if p.get("output_path"):
        lines.append(f"         cropped copy: {p['output_path']}")
    return lines


def _proposals(d: dict) -> list[str]:
    c = d["counts"]
    lines = [f"{d['total']} proposal(s) shown by this filter. All: {c['proposed']} waiting, {c['approved']} approved, "
             f"{c['rejected']} rejected, {c['applied']} cropped.", ""]
    for p in d["proposals"]:
        lines += _proposal_line(p)
    return lines


def _crop_preview(d: dict) -> list[str]:
    left, top, right, bottom = d["box"]
    return [f"Proposal {d['proposal_id']} ({d['name']}): crop rows {top}-{bottom}, columns {left}-{right}",
            f"  result {d['crop_width']}x{d['crop_height']} from {d['image_width']}x{d['image_height']} "
            f"(cuts away {d['removed_fraction']:.0%})"]


def _update_proposal(d: dict) -> list[str]:
    lines = [f"Updated {len(d['updated'])} proposal(s):", ""]
    for p in d["updated"]:
        lines += _proposal_line(p)
    c = d["counts"]
    lines += ["", f"Now: {c['proposed']} waiting, {c['approved']} approved, {c['rejected']} rejected, {c['applied']} cropped."]
    return lines


def _crop(d: dict) -> list[str]:
    header = (f"PLAN (nothing written yet): {d['planned']} approved screenshot(s), folder {d['output_dir']}"
              if d["dry_run"] else
              f"Wrote {d['written']} file(s) in {d['output_dir']}. Skipped {d['skipped']}, failed {d['failed']}.")
    lines = [header, ""]
    for i in d["items"]:
        if i["status"] in ("new", "written"):
            lines.append(f"  {i['status']:<8} {i['name']}  ->  {i['target_path']}")
        else:
            lines.append(f"  {i['status']:<8} {i['name']}  ({i['reason']})")
    if d["dry_run"]:
        lines.append("\nRun the same command with --yes to write these files. Originals are never changed.")
    return lines


def _convert(d: dict) -> list[str]:
    target = d["target_format"].upper()
    header = (f"PLAN (nothing written yet): {d['planned']} photo(s) considered, making {target}, folder {d['output_dir']}"
              if d["dry_run"] else
              f"Wrote {d['written']} {target} file(s) in {d['output_dir']}. Skipped {d['skipped']}, failed {d['failed']}.")
    lines = [header, ""]
    for i in d["items"]:
        if i["status"] in ("new", "written"):
            lines.append(f"  {i['status']:<8} {i['name']}  ->  {i['target_path']}")
        else:
            lines.append(f"  {i['status']:<8} {i['name']}  ({i['reason']})")
    if d["dry_run"] and any(i["status"] == "new" for i in d["items"]):
        lines.append("Run the same command with --yes to write these files.")
    return lines


def _photos(d: dict) -> list[str]:
    lines = [f"{d['shown']} of {d['total']} photo(s), starting at {d['offset']}:", ""]
    for p in d["photos"]:
        size = f"{p['width']}x{p['height']}" if p.get("width") else "?"
        lines.append(f"  id {p['id']:<6} {p['name']}  ({size}, {p.get('format') or '?'})")
    return lines


def _rotate(d: dict) -> list[str]:
    header = (f"PLAN (nothing written yet): {d['planned']} photo(s) to turn, folder {d['output_dir']}" if d["dry_run"]
              else f"Wrote {d['written']} file(s) in {d['output_dir']}. Skipped {d['skipped']}, failed {d['failed']}.")
    lines = [header, ""]
    for i in d["items"]:
        what = f"{i['degrees']} degrees clockwise" if i["degrees"] else "make it upright"
        if i["why"] == "turn-me note":
            what = "has a 'turn me' note: make it upright"
        if i["status"] in ("new", "written"):
            lines.append(f"  {i['status']:<8} id {i['photo_id']:<6} {i['name']}: {what} ->  {i['target_path']}"
                         + (f"  ({i['reason']})" if i.get("reason") else ""))
        else:
            lines.append(f"  {i['status']:<8} id {i['photo_id']:<6} {i['name']}  ({i['reason']})")
    if d["dry_run"] and any(i["status"] == "new" for i in d["items"]):
        lines.append("Run the same command with --yes to write these files.")
    return lines


def _dates(d: dict) -> list[str]:
    lines = [f"{d['total']} suggestion(s). {d['scanned']} photo(s) looked at: {d['with_date']} already have a date, "
             f"{d['without_date']} do not.", ""]
    for i in d["suggestions"]:
        now = i["current_date"] or "no date"
        lines.append(f"  id {i['photo_id']:<6} {i['name']}: {now} -> {i['suggested_date']}  ({i['source']})"
                     + (f"  [{i['problem']}]" if i.get("problem") else ""))
    if d["suggestions"]:
        lines.append("Write them into new copies with: fix-dates --use-file-names --yes   (or --dates 12=2024-01-05T14:30:22 ...)")
    return lines


def _fix_dates(d: dict) -> list[str]:
    header = (f"PLAN (nothing written yet): {d['planned']} photo(s), folder {d['output_dir']}" if d["dry_run"]
              else f"Wrote {d['written']} file(s) in {d['output_dir']}. Skipped {d['skipped']}, failed {d['failed']}.")
    lines = [header, ""]
    for i in d["items"]:
        if i["status"] in ("new", "written"):
            lines.append(f"  {i['status']:<8} id {i['photo_id']:<6} {i['name']}: date {i['date']} ({i['chosen_by']}) ->  {i['target_path']}")
        else:
            lines.append(f"  {i['status']:<8} id {i['photo_id']:<6} {i['name']}  ({i['reason']})")
    if d["dry_run"] and any(i["status"] == "new" for i in d["items"]):
        lines.append("Run the same command with --yes to write these files.")
    return lines


def _rank_analyze(d: dict) -> list[str]:
    head = (f"Measured {d['analyzed']} photo(s) in {d['seconds']:g} s; {d['cached']} were already measured; {d['failed']} could not be read."
            + (" Stopped early." if d["stopped"] else ""))
    return [head, *[f"  {line}" for line in d["failures"]]]


def _goal_line(d: dict) -> str:
    goal = d.get("goal")
    if not goal:
        return ""
    mix = ", ".join(f"{k} {v:g}%" for k, v in goal["mix"].items())
    return f"Goal: {goal['label']} ({mix})."


def _best(d: dict) -> list[str]:
    word = "Lowest scores first" if d["order"] == "worst" else "Best first"
    group = " One per look-alike group." if d.get("one_per_group") else ""
    lines = [f"{d['total']} photo(s). {word}.{group} ({d['measured']} measured)", _goal_line(d), ""]
    start = d["offset"] + 1
    for number, p in enumerate(d["photos"], start=start):
        pt, cp = p["parts"], p["composition"]
        flag = f"   [{', '.join(p['flags'])}]" if p["flags"] else ""
        people = f", people {p['people_score']:.0f}" if p.get("people_score") is not None else ""
        looks = f", looks {p['aesthetic_score']:.0f}" if p.get("aesthetic_score") is not None else ""
        rivals = f"   (best of {p['group_rivals'] + 1} look-alikes)" if p.get("group_rivals") else ""
        lines.append(f"{number:>3}. {p['score']:>5.1f}  id {p['photo_id']:<6} {p['name']}  "
                     f"(sharp {pt['sharpness']:.0f}, light {pt['exposure']:.0f}, clean {pt['noise']:.0f}, "
                     f"size {pt['resolution']:.0f} | subject {cp['subject']:.0f}, placement {cp['placement']:.0f}, "
                     f"horizon {cp['horizon']:.0f}, colour {cp['colour']:.0f}{people}{looks}){flag}{rivals}")
    if d["photos"]:
        lines.append("Explain one with: explain ID")
    return lines


def _copy_best(d: dict) -> list[str]:
    if d["dry_run"]:
        header = f"PLAN (nothing copied yet): {d['selected']} photo(s), {_bytes(d['bytes'])}, into {d['output_dir']}"
    else:
        header = f"Copied {d['copied']} photo(s) ({_bytes(d['bytes'])}) into {d['output_dir']}. Failed: {d['failed']}."
    lines = [header, _goal_line(d), ""]
    for i in d["items"]:
        mark = {"planned": "would copy", "copied": "copied", "failed": "FAILED"}[i["status"]]
        extra = f" ({i['reason']})" if i.get("reason") else ""
        lines.append(f"  {i['rank']:>3}. {i['score']:>5.1f}  {mark}: {Path(i['source']).name} -> {Path(i['target']).name}{extra}")
    if d["dry_run"]:
        lines.append("Copy them for real by adding --yes.")
    return lines


def _people_check(d: dict) -> list[str]:
    lines = [("OK: " if d["works"] else "Not ready: ") + d["detail"],
             f"  mediapipe package: {'installed' if d['package_installed'] else 'not installed'}",
             f"  model file: {d['model_path']} ({'found' if d['model_found'] else 'not found'}; from {d['model_source']})"]
    if d.get("path"):
        lines.append(f"  tested photo: {d['path']}")
    for number, f in enumerate(d["faces"], start=1):
        lines.append(f"  face {number}: size {f['area'] * 100:.1f}% of the picture, blink {f['blink']:.2f}, smile {f['smile']:.2f}, "
                     f"jaw open {f['jaw']:.2f}")
    return lines


def _aesthetic_check(d: dict) -> list[str]:
    lines = [("OK: " if d["works"] else "Not ready: ") + d["detail"],
             f"  onnxruntime: {'installed' if d['runtime_installed'] else 'not installed'}",
             f"  CLIP model: {d['clip_model_path']} ({'found' if d['clip_model_found'] else 'not found'})",
             f"  aesthetic head: {d['head_path']} ({'found' if d['head_found'] else 'not found'}; from {d['head_source']})"]
    if d.get("path"):
        lines.append(f"  tested photo: {d['path']}")
        lines.append(f"  raw score {d['raw_score']:.2f}, ranking score {d['score']:.1f}")
    return lines


def _rank_videos(d: dict) -> list[str]:
    lines = [f"{d['videos']} video(s): measured {d['analyzed']}, already measured {d['cached']}, failed {d['failed']} "
             f"({d['seconds']:g} seconds)."]
    lines += [f"  could not measure {f}" for f in d["failures"]]
    return lines


def _best_videos(d: dict) -> list[str]:
    word = "Lowest scores first" if d["order"] == "worst" else "Best first"
    lines = [f"{d['total']} video(s). {word}. ({d['measured']} measured)", _goal_line(d), ""]
    for number, v in enumerate(d["videos"], start=d["offset"] + 1):
        flag = f"   [{', '.join(v['flags'])}]" if v["flags"] else ""
        shake = "n/a" if v["shake"] is None else f"{v['shake']:.2f}"
        lines.append(f"{number:>3}. {v['score']:>5.1f}  {v['name']}  ({v['duration']:g}s, {v['width']}x{v['height']}, "
                     f"technical {v['technical_score']:.0f}, composition {v['composition_score']:.0f}, shake {shake}, "
                     f"best moment {v['best_frame_seconds']:g}s){flag}")
    return lines


def _copy_best_videos(d: dict) -> list[str]:
    if d["dry_run"]:
        header = f"PLAN (nothing copied yet): {d['selected']} file(s) into {d['output_dir']}"
    else:
        header = f"Copied {d['copied']} file(s) ({_bytes(d['bytes'])}) into {d['output_dir']}. Failed: {d['failed']}."
    lines = [header, _goal_line(d), ""]
    for i in d["items"]:
        mark = {"planned": "would copy", "copied": "copied", "failed": "FAILED"}[i["status"]]
        what = "best frame of" if i["kind"] == "frame" else "video"
        extra = f" ({i['reason']})" if i.get("reason") else ""
        lines.append(f"  {i['rank']:>3}. {i['score']:>5.1f}  {mark} {what} {Path(i['source']).name} -> {Path(i['target']).name}{extra}")
    if d["dry_run"]:
        lines.append("Copy them for real by adding --yes.")
    return lines


def _explain(d: dict) -> list[str]:
    return list(d["lines"])


def _bytes(n: int | float) -> str:
    value = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if abs(value) < 1024:
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def _media(d: dict) -> list[str]:
    lines = [f"{d['photo_count']} photo(s) ({_bytes(d['photo_bytes'])}), {d['video_count']} video(s) ({_bytes(d['video_bytes'])})"
             + (f", {d['other_files_ignored']} other file(s) ignored" if d["other_files_ignored"] else ""), ""]
    for f in d["files"]:
        lines.append(f"  {f['kind']:<6} {_bytes(f['size_bytes']):>9}  {f['relative_path']}")
    return lines


def _compress(d: dict) -> list[str]:
    if d["dry_run"]:
        header = (f"PLAN (nothing written yet): {d['planned']} file(s), preset {d['preset']} (photo quality {d['photo_quality']}). "
                  f"About {_bytes(d['source_bytes'])} -> {_bytes(d['result_bytes'])}, saving {_bytes(d['saved_bytes'])} ({d['saved_percent']:g}%).")
    else:
        header = (f"Wrote {d['written']} file(s) to {d['output_dir']}. Skipped {d['skipped']}, failed {d['failed']}. "
                  f"{_bytes(d['source_bytes'])} -> {_bytes(d['result_bytes'])}, saved {_bytes(d['saved_bytes'])} ({d['saved_percent']:g}%).")
    if d.get("cannot_compress"):
        header = d["message"] + "\n" + header
    lines = [header, f"Folder for the new files: {d['output_dir']}"]
    if d.get("ffmpeg"):
        lines.append(f"ffmpeg: {d['ffmpeg']}")
    lines.append("")
    for e in d["estimates"]:
        lines.append(f"  {e['format']}: {e['files']} file(s), about {e['average_saving_percent']:g}% smaller (from {e['sampled']} sample(s))")
    if d["estimates"]:
        lines.append("")
    for i in d["items"]:
        if i["status"] in ("new", "written"):
            size = _bytes(i["output_bytes"] if i["output_bytes"] is not None else (i["estimated_bytes"] or i["source_bytes"]))
            tag = f"  [{i['similarity_label']}]" if i.get("similarity_label") and i["similarity_label"] != "identical" else ""
            lines.append(f"  {i['status']:<8} {i['name']}: {_bytes(i['source_bytes'])} -> {size}{tag}"
                         + (f"  ({i['reason']})" if i.get("reason") else ""))
            if i.get("detail"):
                lines.append(f"           {i['detail']}")
        else:
            lines.append(f"  {i['status']:<8} {i['name']}  ({i['reason']})")
    if d["dry_run"] and any(i["status"] == "new" for i in d["items"]):
        lines.append("Run the same command with --yes to write these files.")
    return lines


def _stop(d: dict) -> list[str]:
    return [d["message"]]


def _tools(d: dict) -> list[str]:
    width = max((len(t["name"]) for t in d["tools"]), default=10)
    lines = []
    for t in d["tools"]:
        how = f"command: {t['command']}" if t["command"] else f"use: call {t['name']}"
        lines.append(f"{t['name'].ljust(width)}  {t['summary']}  [{how}]")
    return lines


def _prompts(d: dict) -> list[str]:
    return [f"{p['name']}: {p['description']}" for p in d["prompts"]]


def _resources(d: dict) -> list[str]:
    return [f"{r['uri']}: {r['description']}" for r in d["resources"]]


FORMATTERS = {
    "setup": _setup, "bootstrap": _bootstrap, "scan": _scan, "status": _status, "rehash": _rehash, "clip-check": _clip_check, "find": _find,
    "groups": _groups, "preview": _preview, "savings": _savings, "suggest-albums": _suggest,
    "create-albums": _create, "report": _report, "find-screenshots": _find_screenshots,
    "proposals": _proposals, "crop-preview": _crop_preview, "update-proposal": _update_proposal, "approve": _update_proposal, "reject": _update_proposal,
    "undo": _update_proposal, "crop": _crop, "convert": _convert, "media": _media, "stop-compress": _stop, "compress": _compress, "photos": _photos, "rotate": _rotate, "dates": _dates, "rank": _rank_analyze, "best": _best, "copy-best": _copy_best, "people-check": _people_check, "aesthetic-check": _aesthetic_check, "rank-videos": _rank_videos, "best-videos": _best_videos,
    "copy-best-videos": _copy_best_videos, "explain": _explain, "fix-dates": _fix_dates,
    "tools": _tools, "prompts": _prompts, "resources": _resources,
}


def format_result(command: str, data: dict) -> str:
    """Readable text for a command's result. Unknown shapes fall back to JSON."""
    if "text" in data and len(data) == 1:
        return data["text"]
    formatter = FORMATTERS.get(command)
    if formatter is None:
        return to_json(data)
    try:
        lines = formatter(data)
    except (KeyError, TypeError):
        return to_json(data)  # a newer server changed the result's shape: show it as it is
    return "\n".join([*lines, *_notes(data)]).rstrip()
