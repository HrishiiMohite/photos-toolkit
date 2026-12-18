"""Measuring photos (cached in the database) and scoring them. Photos are only ever read."""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from ...core import aesthetic as aesthetic_runtime
from ...core import faces as face_runtime
from ...core.context import AppContext
from ...core.imaging import ImageReadError, data_uri, ensure_thumbnail
from ...core.logging import safe_text
from ...core.outputs import OutputDirError, ensure_outside_library, resolve_output_dir
from ...core.platform import resolve_user_path, to_long_path
from ..edit.service import _inside, _key
from ..match import store as match_store
from . import goals, scoring
from .analysis import LAYERS, measure_layers
from .models import (AnalyzeResult, CopiedPhoto, CopyBestResult, ExplainResult, GoalInfo, ListBestResult,
                     PeopleCheckResult, AestheticCheckResult, ScoredPhoto)

ProgressFn = Callable[[int, int, str], None]
RANK_LOCK = threading.Lock()
CANCEL = threading.Event()
MAX_FAILURES_SHOWN = 20


class RankError(Exception):
    """The request cannot be done. The message says why and what to do."""


def request_stop() -> bool:
    """Ask a running analysis to stop after the photos in progress. Returns True when one is running."""
    running = RANK_LOCK.locked()
    if running:
        CANCEL.set()
    return running


def _rows(ctx: AppContext, folder: str | None):
    with ctx.db.session() as conn:
        rows = conn.execute("SELECT id, path, size, mtime_ns, width, height FROM photos ORDER BY path").fetchall()
    if not rows:
        raise RankError("The photo index is empty. Read a folder of photos first (library_scan_folder, or the Read photos step).")
    if folder:
        key = _key(str(resolve_user_path(folder)))
        rows = [r for r in rows if _inside(r["path"], key)]
        if not rows:
            raise RankError(f"No scanned photos are inside '{safe_text(folder)}'. Check the folder path, or read that folder first.")
    return rows


def _cached(ctx: AppContext, ids: list[int]) -> dict[int, dict[str, dict]]:
    """{photo_id: {layer: {algo, size, mtime, metrics}}} for the saved measurements."""
    found: dict[int, dict[str, dict]] = {}
    with ctx.db.session() as conn:
        for start in range(0, len(ids), 500):
            chunk = ids[start: start + 500]
            marks = ",".join("?" * len(chunk))
            for r in conn.execute(
                f"SELECT photo_id, layer, algo_version, file_size, file_mtime_ns, metrics FROM photo_quality "
                f"WHERE photo_id IN ({marks})", chunk
            ):
                found.setdefault(r["photo_id"], {})[r["layer"]] = {
                    "algo": r["algo_version"], "size": r["file_size"], "mtime": r["file_mtime_ns"], "metrics": json.loads(r["metrics"])}
    return found


def _fresh_layers(row, layers: dict[str, dict], aesthetic_key: str | None = None) -> dict[str, dict]:
    """The saved layers that still match the file and the current maths (the aesthetic layer also: the model files now in place)."""
    return {name: c for name, c in layers.items()
            if name in scoring.LAYER_VERSIONS and c["algo"] == scoring.LAYER_VERSIONS[name] and c["size"] == row["size"]
            and c["mtime"] == row["mtime_ns"] and (name != "aesthetic" or (aesthetic_key and c["metrics"].get("key") == aesthetic_key))}


def analyze_photos(ctx: AppContext, folder: str | None = None, force: bool = False,
                   progress: ProgressFn | None = None, workers: int | None = None,
                   only_ids: set[int] | None = None, people: bool | None = None,
                   aesthetic: bool | None = None) -> AnalyzeResult:
    """Measure every scanned photo in `folder` (or all) that is new, changed or measured with older maths.

    people: None = also measure faces when the optional face model is set up; True = must (error if not set up); False = never.
    """
    ready, why = face_runtime.availability(ctx.settings)
    if people and not ready:
        raise RankError(why + " Or leave the people layer off (--no-people).")
    use_people = ready if people is None else bool(people)
    aes_ready, aes_why = aesthetic_runtime.availability(ctx.settings)
    if aesthetic and not aes_ready:
        raise RankError(aes_why + " Or leave the learned score off (--no-aesthetic).")
    use_aesthetic = aes_ready if aesthetic is None else bool(aesthetic)
    aes_key = aesthetic_runtime.current_key(ctx.settings) if use_aesthetic else None
    if not RANK_LOCK.acquire(blocking=False):
        raise RankError("A ranking analysis is already running. Wait for it to finish, or stop it, then try again.")
    CANCEL.clear()
    started = time.monotonic()
    try:
        rows = _rows(ctx, folder)
        if only_ids is not None:
            rows = [r for r in rows if r["id"] in only_ids]
        cache = _cached(ctx, [r["id"] for r in rows])
        wanted = set(LAYERS) | ({"people"} if use_people else set()) | ({"aesthetic"} if use_aesthetic else set())
        backend = aes_backend = None
        todo, cached = [], 0
        for r in rows:
            needed = set(wanted) if force else wanted - set(_fresh_layers(r, cache.get(r["id"], {}), aes_key))
            if needed:
                todo.append((r, needed))
            else:
                cached += 1
        if use_people and todo and any("people" in needed for _, needed in todo):
            try:
                backend = face_runtime.load_backend(ctx.settings.face_model_path)
            except face_runtime.FacesError as exc:
                raise RankError(str(exc)) from exc
        if use_aesthetic and any("aesthetic" in needed for _, needed in todo):
            try:
                aes_backend = aesthetic_runtime.load_backend(ctx.settings)
            except aesthetic_runtime.AestheticError as exc:
                raise RankError(str(exc)) from exc
            aes_key = aes_backend.key
        failures: list[str] = []
        analyzed, done = 0, 0

        def work(item):
            row, needed = item
            if CANCEL.is_set():
                return row, None, "stopped"
            try:
                return row, measure_layers(Path(row["path"]), needed, backend, aes_backend), None
            except ImageReadError as exc:
                return row, None, str(exc)
            except Exception as exc:                      # one odd file must not stop the whole run
                return row, None, f"{type(exc).__name__}: {safe_text(exc)}"

        stopped = False
        pool_size = max(1, min(workers or (os.cpu_count() or 2), 8))
        with ThreadPoolExecutor(max_workers=pool_size) as pool, ctx.db.session() as conn:
            for row, layers, problem in pool.map(work, todo):
                done += 1
                if problem == "stopped":
                    stopped = True
                    continue
                if progress:
                    progress(done, len(todo), f"Measuring photo {done} of {len(todo)}: {Path(row['path']).name}")
                if layers is None:
                    failures.append(f"{Path(row['path']).name}: {problem}")
                    continue
                for layer, metrics in layers.items():
                    conn.execute(
                        "INSERT INTO photo_quality (photo_id, layer, algo_version, file_size, file_mtime_ns, metrics, analyzed_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(photo_id, layer) DO UPDATE SET algo_version = excluded.algo_version, "
                        "file_size = excluded.file_size, file_mtime_ns = excluded.file_mtime_ns, metrics = excluded.metrics, "
                        "analyzed_at = excluded.analyzed_at",
                        (row["id"], layer, scoring.LAYER_VERSIONS[layer], row["size"], row["mtime_ns"], json.dumps(metrics),
                         datetime.now(timezone.utc).isoformat(timespec="seconds")),
                    )
                analyzed += 1
        notes = []
        if not use_people:
            notes.append("People (closed eyes, smiles) are not judged: " + (why if not ready else "the people layer is off") +
                         " Details: docs/PEOPLE.md.")
        if not use_aesthetic:
            notes.append("The learned 'looks good' score is not used: " + (aes_why if not aes_ready else "it is off") +
                         " Details: docs/AESTHETIC.md.")
        if stopped:
            notes.append("Stopped. Photos measured so far are saved; run it again to continue.")
        if failures:
            notes.append(f"{len(failures)} photo(s) could not be read and are left out of the ranking.")
        return AnalyzeResult(folder=folder, photos=len(rows), analyzed=analyzed, cached=cached, failed=len(failures),
                             stopped=stopped, seconds=round(time.monotonic() - started, 2),
                             failures=failures[:MAX_FAILURES_SHOWN], notes=notes)
    finally:
        CANCEL.clear()
        RANK_LOCK.release()


def _goal(goal: str | None, weights: dict[str, float] | None) -> tuple[goals.Goal, GoalInfo]:
    try:
        chosen = goals.resolve_goal(goal, weights)
    except goals.GoalError as exc:
        raise RankError(str(exc)) from exc
    return chosen, GoalInfo(name=chosen.name, label=chosen.label, mix=chosen.mix)


def _scored(ctx: AppContext, folder: str | None, goal: goals.Goal | None = None) -> tuple[list[tuple[ScoredPhoto, dict]], int]:
    """(photo, raw measurements by layer) for every fully measured photo in scope, best first, and how many are not."""
    rows = _rows(ctx, folder)
    cache = _cached(ctx, [r["id"] for r in rows])
    usable = []
    aes_key = aesthetic_runtime.current_key(ctx.settings)
    for r in rows:
        fresh = _fresh_layers(r, cache.get(r["id"], {}), aes_key)
        if set(LAYERS) <= set(fresh):
            usable.append((r, {name: fresh[name]["metrics"] for name in (*LAYERS, "people", "aesthetic") if name in fresh}))
    goal = goal or goals.resolve_goal()
    population = [m["technical"]["sharp_top"] for _, m in usable]
    aes_population = [m["aesthetic"]["raw"] for _, m in usable if m.get("aesthetic")]
    scored: list[tuple[ScoredPhoto, dict]] = []
    for r, m in usable:
        t_parts = scoring.technical_parts(m["technical"], population)
        c_parts = scoring.composition_parts(m["composition"])
        t_score, c_score = scoring.technical_score(t_parts), scoring.composition_score(c_parts)
        p_score, p_flags, p_reasons, p_count = (scoring.people_result(m["people"]) if m.get("people") else (None, [], [], 0))
        a_score = scoring.aesthetic_score(m["aesthetic"]["raw"], aes_population) if m.get("aesthetic") else None
        a_reasons = ([] if a_score is None else ["The learned aesthetic score rates it highly."] if a_score >= 75
                     else ["The learned aesthetic score rates it low."] if a_score <= 25 else [])
        flags, reasons = scoring.describe(m["technical"], t_parts)
        c_flags, c_reasons = scoring.describe_composition(m["composition"], c_parts)
        u_flags, u_reasons = scoring.describe_utility(m["utility"])
        width, height = int(m["technical"]["width"]), int(m["technical"]["height"])
        fit = scoring.crop_fit(m["composition"], width, height)
        scored.append((ScoredPhoto(
            photo_id=r["id"], path=r["path"], name=Path(r["path"]).name,
            score=scoring.combined_score(t_score, c_score, m["utility"]["kind"], goal.mix, fit, p_score, a_score), technical_score=t_score,
            people_score=p_score, faces=p_count, aesthetic_score=a_score,
            composition_score=c_score, crop_fit=fit, parts=t_parts, composition=c_parts, utility=m["utility"]["kind"],
            flags=[*u_flags, *p_flags, *flags, *c_flags], reasons=[*u_reasons, *p_reasons, *a_reasons, *reasons, *c_reasons],
            width=width, height=height), m))
    scored.sort(key=lambda item: (-item[0].score, item[0].path))
    return scored, len(rows) - len(usable)


def score_photos(ctx: AppContext, folder: str | None = None, goal: str | None = None,
                 weights: dict[str, float] | None = None) -> tuple[list[ScoredPhoto], int]:
    """Scores for every measured photo in scope, best first, and how many photos still have no measurement.

    Sharpness is also compared with the other photos in the folder when there are enough of them.
    """
    scored, missing = _scored(ctx, folder, _goal(goal, weights)[0])
    return [photo for photo, _ in scored], missing


def _collapse_groups(ctx: AppContext, photos: list[ScoredPhoto], strict: bool = True) -> tuple[list[ScoredPhoto], int, list[str]]:
    """Keep only the best photo of each look-alike group (groups come from the last match run).

    `photos` must be best first. Returns (photos, how many were hidden, notes). Without a match run, strict=True
    raises and strict=False keeps every photo and says so.
    """
    with ctx.db.session() as conn:
        run = match_store.latest_run(conn)
        if run is None and not strict:
            return photos, 0, ["No look-alike search has been run yet, so every photo is considered. Run find first to keep only "
                               "one photo per group."]
        if run is None:
            raise RankError("one_per_group needs the look-alike groups. Find duplicates and similar photos first "
                            "(the find command), then try again.")
        stale = match_store.is_stale(conn, run)
        group_of: dict[int, int] = {}
        for r in conn.execute("SELECT m.photo_id, m.group_id FROM match_members m JOIN match_groups g ON g.id = m.group_id "
                              "WHERE g.run_id = ? ORDER BY m.group_id", (run["id"],)):
            group_of.setdefault(r["photo_id"], r["group_id"])
    winners: dict[int, ScoredPhoto] = {}
    kept: list[ScoredPhoto] = []
    hidden = 0
    for photo in photos:
        gid = group_of.get(photo.photo_id)
        if gid is None:
            kept.append(photo)
        elif gid in winners:
            winners[gid].group_rivals += 1
            hidden += 1
        else:
            photo.group_id = gid
            winners[gid] = photo
            kept.append(photo)
    notes = [f"{hidden} look-alike photo(s) are hidden because a better one from the same group is listed."] if hidden else []
    if stale:
        notes.append("Photos were read after the last look-alike search, so the groups may be out of date. Run find again to refresh them.")
    return kept, hidden, notes


def _ranked(ctx: AppContext, folder: str | None, order: str, top: int | None, min_score: float | None,
            measure_first: bool, goal: goals.Goal, one_per_group: bool, progress: ProgressFn | None, strict: bool = True):
    """(selected photos in listing order, measured count, missing count, analysis, notes)."""
    analysis = analyze_photos(ctx, folder, progress=progress) if measure_first else None
    if analysis and analysis.stopped:
        raise RankError("Stopped before every photo was measured. Photos measured so far are saved; run it again to continue.")
    scored, missing = _scored(ctx, folder, goal)
    photos = [photo for photo, _ in scored]
    measured = len(photos)
    notes: list[str] = []
    if one_per_group:
        photos, _, group_notes = _collapse_groups(ctx, photos, strict)
        notes += group_notes
    if min_score is not None:
        photos = [p for p in photos if p.score >= min_score]
    if order == "worst":
        photos = photos[::-1]
    if top is not None:
        photos = photos[:top]
    return photos, measured, missing, analysis, notes


def _with_thumbnails(ctx: AppContext, page: list[ScoredPhoto], size: int) -> list[ScoredPhoto]:
    """Add a small upright picture to each photo (cached on disk). A picture that cannot be made is simply left out."""
    if not page:
        return page
    ids = [p.photo_id for p in page]
    with ctx.db.session() as conn:
        marks = ",".join("?" * len(ids))
        sha = {r["id"]: r["sha256"] for r in conn.execute(f"SELECT id, sha256 FROM photos WHERE id IN ({marks})", ids)}
    out = []
    for photo in page:
        thumb = None
        try:
            if sha.get(photo.photo_id) and Path(photo.path).is_file():
                thumb = data_uri(ensure_thumbnail(Path(photo.path), sha[photo.photo_id], ctx.settings.thumbs_dir, size=size).read_bytes())
        except (ImageReadError, OSError, ValueError):
            thumb = None
        out.append(photo.model_copy(update={"thumbnail": thumb}))
    return out


def best_photos(ctx: AppContext, folder: str | None = None, order: str = "best", top: int | None = None,
                min_score: float | None = None, offset: int = 0, limit: int = 20, measure_first: bool = True,
                progress: ProgressFn | None = None, goal: str | None = None, weights: dict[str, float] | None = None,
                one_per_group: bool = False, thumbnail_size: int = 0) -> ListBestResult:
    chosen, info = _goal(goal, weights)
    photos, measured, missing, analysis, notes = _ranked(ctx, folder, order, top, min_score, measure_first, chosen,
                                                         one_per_group, progress)
    page = photos[offset: offset + limit]
    if thumbnail_size:
        page = _with_thumbnails(ctx, page, thumbnail_size)
    if missing and not measure_first:
        notes.append(f"{missing} photo(s) have no score yet. Run the rank command (or leave measuring on) first.")
    elif missing:
        notes.append(f"{missing} photo(s) could not be read and are not ranked.")
    if offset + len(page) < len(photos):
        notes.append(f"Showing {offset + 1}-{offset + len(page)} of {len(photos)}. Use offset={offset + len(page)} for the next page.")
    if measured and measured < scoring.RELATIVE_MIN_PHOTOS:
        notes.append(f"Only {measured} photos: sharpness is judged on its own, not against the rest of the folder.")
    return ListBestResult(folder=folder, goal=info, one_per_group=one_per_group, order=order, measured=measured,
                          not_measured=missing, total=len(photos), offset=offset, shown=len(page), photos=page,
                          analysis=analysis, notes=notes)


def _copy_name(rank: int, name: str, taken: set[str], out: Path) -> str:
    stem, dot, ext = name.rpartition(".")
    stem, ext = (stem, "." + ext) if dot else (name, "")
    candidate, n = f"{rank:03d}_{name}", 2
    while candidate.casefold() in taken or os.path.lexists(to_long_path(out / candidate)):
        candidate = f"{rank:03d}_{stem} ({n}){ext}"
        n += 1
    taken.add(candidate.casefold())
    return candidate


def copy_best_photos(ctx: AppContext, folder: str | None = None, goal: str | None = None,
                     weights: dict[str, float] | None = None, top: int = 20, min_score: float | None = None,
                     one_per_group: bool = True, output_dir: str | None = None, dry_run: bool = True,
                     confirm: bool = False, measure_first: bool = True, progress: ProgressFn | None = None) -> CopyBestResult:
    """Copy the best photos into a NEW folder as numbered copies (001_name.jpg ...). Originals are never changed."""
    if not dry_run and not confirm:
        raise RankError("Copying needs both dry_run=false AND confirm=true. Run with dry_run=true first to see the list, "
                        "then repeat with dry_run=false and confirm=true.")
    chosen, info = _goal(goal, weights)
    try:
        out, chosen_by_caller = resolve_output_dir(output_dir, ctx.settings.best_dir)
        with ctx.db.session() as conn:
            ensure_outside_library(conn, out)
    except OutputDirError as exc:
        raise RankError(str(exc)) from exc
    notes: list[str] = []
    photos, _, missing, _, group_notes = _ranked(ctx, folder, "best", top, min_score, measure_first, chosen, one_per_group, progress, strict=False)
    notes += group_notes
    if missing:
        notes.append(f"{missing} photo(s) could not be read and are not considered.")
    if not photos:
        raise RankError("No photo matches. Lower min_score, or measure the photos first.")
    taken: set[str] = set()
    items: list[CopiedPhoto] = []
    total_bytes = 0
    for rank, photo in enumerate(photos, start=1):
        target = out / _copy_name(rank, photo.name, taken, out)
        try:
            size = os.stat(to_long_path(Path(photo.path))).st_size
        except OSError as exc:
            items.append(CopiedPhoto(rank=rank, photo_id=photo.photo_id, score=photo.score, source=photo.path, target=str(target),
                                     status="failed", reason=f"cannot read the original: {safe_text(exc)}"))
            continue
        items.append(CopiedPhoto(rank=rank, photo_id=photo.photo_id, score=photo.score, source=photo.path, target=str(target),
                                 status="planned"))
        total_bytes += size
    if not dry_run:
        try:
            out.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise RankError(f"Cannot create the folder {out}: {safe_text(exc)}") from exc
        total_bytes = 0
        for item in items:
            if item.status != "planned":
                continue
            target, temp = Path(item.target), Path(item.target).with_name("." + Path(item.target).name + ".part")
            try:
                shutil.copy2(to_long_path(Path(item.source)), to_long_path(temp))
                if os.path.lexists(to_long_path(target)):
                    raise FileExistsError(str(target))
                os.replace(to_long_path(temp), to_long_path(target))
                item.status = "copied"
                total_bytes += os.stat(to_long_path(target)).st_size
            except Exception as exc:
                item.status, item.reason = "failed", safe_text(exc)
                try:
                    os.remove(to_long_path(temp))
                except OSError:
                    pass
    copied = sum(1 for i in items if i.status == "copied")
    failed = sum(1 for i in items if i.status == "failed")
    if dry_run:
        notes.append("Nothing was copied. Repeat with dry_run=false and confirm=true to copy. Originals are never changed or moved.")
    return CopyBestResult(dry_run=dry_run, goal=info, one_per_group=one_per_group, output_dir=str(out),
                          chosen_by_caller=chosen_by_caller, selected=len(items), copied=copied, failed=failed,
                          bytes=total_bytes, items=items, notes=notes)


def _bar(value: float) -> str:
    filled = int(round(value / 10))
    return "#" * filled + "." * (10 - filled)


def explain_photo(ctx: AppContext, photo_id: int | None = None, path: str | None = None, folder: str | None = None,
                  progress: ProgressFn | None = None, goal: str | None = None,
                  weights: dict[str, float] | None = None) -> ExplainResult:
    if photo_id is None and not path:
        raise RankError("Say which photo: give photo_id (the number shown in lists) or path (its full path).")
    everything = _rows(ctx, None)
    if photo_id is not None:
        match = [r for r in everything if r["id"] == photo_id]
    else:
        key = _key(str(resolve_user_path(path)))
        match = [r for r in everything if _key(r["path"]) == key]
    if not match:
        raise RankError(f"That photo is not in the index. Read its folder first, then use rank or best to see valid ids.")
    chosen, info = _goal(goal, weights)
    row = match[0]
    scope_rows = {r["id"] for r in _rows(ctx, folder)} if folder else None
    if scope_rows is not None and row["id"] not in scope_rows:
        raise RankError("That photo is not inside the folder you gave for comparison.")
    analyze_photos(ctx, folder, progress=progress, only_ids={row["id"]})
    # Score against the others measured in scope; measure none of them here (use rank / best for that).
    scored, _ = _scored(ctx, folder, chosen)
    for position, (photo, metrics) in enumerate(scored, start=1):
        if photo.photo_id == row["id"]:
            break
    else:
        raise RankError(f"'{safe_text(Path(row['path']).name)}' could not be read, so it has no score.")
    lines = [f"{photo.name}: score {photo.score:g} out of 100, number {position} of {len(scored)} measured photos"
             + (f" in {safe_text(folder)}." if folder else "."),
             f"Goal: {chosen.label}. Technical quality {photo.technical_score:g} (counts {chosen.mix.get('technical', 0):g}%), "
             f"composition and colour {photo.composition_score:g} (counts {chosen.mix.get('composition', 0):g}%), "
             f"crop fit {photo.crop_fit:g} (counts {chosen.mix.get('cropfit', 0):g}%)"
             + (f", people {photo.people_score:g} (counts {chosen.mix.get('people', 0):g}%)" if photo.people_score is not None else "")
             + (f", looks-good (learned) {photo.aesthetic_score:g} (counts {chosen.mix.get('aesthetic', 0):g}%)" if photo.aesthetic_score is not None else "")
             + "."
             + (f" Capped because it is a {photo.utility}." if photo.utility else ""), "", "Technical quality"]
    for name, weight in scoring.WEIGHTS.items():
        value = getattr(photo.parts, name)
        lines.append(f"  {name:<11} {value:>5.1f}  [{_bar(value)}]  counts {weight}%")
    lines.append("Composition and colour")
    for name, weight in scoring.COMPOSITION_WEIGHTS.items():
        value = getattr(photo.composition, name)
        lines.append(f"  {name:<11} {value:>5.1f}  [{_bar(value)}]  counts {weight}%")
    lines += ["", *[f"  - {reason}" for reason in photo.reasons]] if photo.reasons else []
    tech = metrics["technical"]
    lines += ["", f"Size {photo.width} x {photo.height} ({tech['megapixels']:g} megapixels). Edge detail {tech['sharp_top']:g}, "
              f"grain {tech['noise_sigma']:g}, average brightness {tech['mean']:g} of 255."]
    return ExplainResult(photo=photo, goal=info, rank=position, of=len(scored), folder=folder, weights=dict(scoring.WEIGHTS),
                         measurements=metrics, lines=lines,
                         notes=["Scores are relative: sharpness is compared with the rest of the folder, so the same photo can score "
                                "differently next to other photos."] if len(scored) >= scoring.RELATIVE_MIN_PHOTOS else [])


def check_people(ctx: AppContext, path: str | None = None) -> PeopleCheckResult:
    """Is the optional face model ready? Optionally run it on one photo and show what it sees."""
    settings = ctx.settings
    model = settings.face_model_path
    installed = face_runtime.package_installed()
    result = dict(package_installed=installed, model_path=str(model), model_found=model.is_file(),
                  model_source="PHOTOS_TOOLKIT_FACE_MODEL" if settings.face_model else "models folder (default name)")
    ready, why = face_runtime.availability(settings)
    if not ready:
        return PeopleCheckResult(works=False, detail=why, **result)
    try:
        backend = face_runtime.load_backend(model)
        notes = []
        faces: list[dict] = []
        tested = None
        import numpy as np
        if path:
            from ...core.imaging import load_image, register_heif
            from . import people as people_layer
            tested = resolve_user_path(path)
            if not tested.is_file():
                raise RankError(f"'{path}' is not a file. Give the full path of one photo.")
            register_heif()
            rgb = np.asarray(load_image(tested, max_side=1024).image, dtype="uint8")
            faces = people_layer.measure(rgb, backend)["faces"]
            main = scoring.main_faces({"faces": faces})
            notes.append(f"{len(faces)} face(s) found, {len(main)} big enough to be judged. blink 0 = eyes open, 1 = closed; "
                         "smile 0 = none, 1 = broad.")
        else:
            backend.detect(np.zeros((64, 64, 3), dtype="uint8"))              # a blank picture: proves the model runs
            notes.append("Test it on a real photo with a person: people-check --path FULL_PATH_OF_PHOTO.")
        return PeopleCheckResult(works=True, detail="The face model loaded and ran.",
                                 path=str(tested) if tested else None, faces=faces, notes=notes, **result)
    except face_runtime.FacesError as exc:
        return PeopleCheckResult(works=False, detail=str(exc), **result)


def check_aesthetic(ctx: AppContext, path: str | None = None) -> AestheticCheckResult:
    """Are the CLIP model and the aesthetic head ready? Optionally score one photo and show the head's own number."""
    settings = ctx.settings
    info = dict(runtime_installed=aesthetic_runtime.clip.runtime_version() is not None,
                clip_model_path=str(settings.clip_model_path), clip_model_found=settings.clip_model_path.is_file(),
                head_path=str(settings.aesthetic_head_path), head_found=settings.aesthetic_head_path.is_file(),
                head_source="PHOTOS_TOOLKIT_AESTHETIC_MODEL" if settings.aesthetic_head else "models folder (default name)")
    ready, why = aesthetic_runtime.availability(settings)
    if not ready:
        return AestheticCheckResult(works=False, detail=why, **info)
    try:
        backend = aesthetic_runtime.load_backend(settings)
    except aesthetic_runtime.AestheticError as exc:
        return AestheticCheckResult(works=False, detail=str(exc), **info)
    notes = [f"CLIP model {backend.model.path.name} ({backend.model.dim} numbers per picture) and head "
             f"{settings.aesthetic_head_path.name} work together."]
    if not path:
        notes.append("Test it on a photo: aesthetic-check --path FULL_PATH_OF_PHOTO.")
        return AestheticCheckResult(works=True, detail="Both files loaded and match.", notes=notes, **info)
    tested = resolve_user_path(path)
    if not tested.is_file():
        raise RankError(f"'{path}' is not a file. Give the full path of one photo.")
    from ...core.imaging import load_image, register_heif
    register_heif()
    raw = backend.raw_score(load_image(tested, max_side=1024).image)
    notes.append("raw is the head's own number (about 1-10, higher = more pleasing); score is what ranking uses when it is "
                 "judged alone (with 20+ photos it is judged against the rest of the folder).")
    return AestheticCheckResult(works=True, detail="Both files loaded and match.", path=str(tested), raw_score=round(raw, 3),
                                score=scoring.aesthetic_score(raw), notes=notes, **info)
