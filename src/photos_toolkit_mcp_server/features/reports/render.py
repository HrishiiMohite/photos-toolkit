"""Turn report data into CSV, JSON or HTML text. Pure functions: no database, no files."""
from __future__ import annotations

import csv
import html
import io
import json
from dataclasses import dataclass, field
from datetime import datetime

from ...core.platform import format_bytes
from ..match.models import MatchGroup


@dataclass
class ReportData:
    created_at: datetime
    run: dict                      # a match_runs row
    stale: bool
    library_photos: int
    groups: list[MatchGroup]       # the groups included in the report
    groups_total: int
    files_removable: int
    bytes_reclaimable: int
    exact_files: int = 0
    similar_files: int = 0
    include_album_copies: bool = False
    thumbs: dict[int, str] = field(default_factory=dict)   # photo_id -> data: URI


# ---------- JSON ----------

def render_json(d: ReportData) -> str:
    doc = {
        "report": {"generated_at": d.created_at.isoformat(timespec="seconds"), "tool": "photos-toolkit"},
        "search": {k: d.run[k] for k in ("id", "created_at", "mode_requested", "mode_used", "method",
                                         "max_distance", "photos_considered", "message")}
                  | {"rotations": bool(d.run.get("rotations", 0))},
        "summary": {
            "library_photos": d.library_photos, "groups_total": d.groups_total, "groups_in_report": len(d.groups),
            "files_removable": d.files_removable, "bytes_reclaimable": d.bytes_reclaimable,
            "readable": format_bytes(d.bytes_reclaimable), "exact_files": d.exact_files,
            "similar_files": d.similar_files, "results_may_be_outdated": d.stale,
        },
        "groups": [g.model_dump(mode="json") for g in d.groups],
    }
    return json.dumps(doc, indent=2, ensure_ascii=False)


# ---------- CSV ----------

CSV_COLUMNS = ["group_id", "match_type", "group_score", "album_copy", "role", "file_name", "path", "size_bytes",
               "width", "height", "taken_at", "distance_to_keeper", "similarity", "turn_degrees_to_match", "group_reclaimable_bytes"]


def _cell(value: object) -> object:
    """Stop spreadsheets from running text that starts with = + - @ as a formula."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def render_csv(d: ReportData) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    for g in d.groups:
        for m in g.members:
            writer.writerow([_cell(v) for v in (
                g.group_id, g.match_type, g.score, int(g.album_copy), "keep" if m.is_keeper else "duplicate",
                m.file_name, m.path, m.size, m.width, m.height,
                m.taken_at.isoformat() if m.taken_at else "", m.distance_to_keeper, m.similarity,
                m.rotation_degrees, g.reclaimable_bytes,
            )])
    return out.getvalue()


# ---------- HTML ----------

CSS = """
:root{--bg:#f6f7f9;--card:#fff;--text:#1d2330;--muted:#667085;--line:#e3e6eb;--keep:#16803c;--keepbg:#e8f6ed;--accent:#2f5bd8}
@media (prefers-color-scheme:dark){:root{--bg:#14171c;--card:#1c2027;--text:#e8eaee;--muted:#9aa3b2;--line:#2d333d;--keep:#4cc577;--keepbg:#183324;--accent:#7b9cff}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:15px/1.5 system-ui,sans-serif}
main{max-width:1100px;margin:0 auto;padding:24px 16px 64px}h1{margin:0 0 4px;font-size:1.6rem}
.sub{color:var(--muted);margin:0 0 20px}.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin-bottom:20px}
.stat{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px}.stat b{display:block;font-size:1.35rem}
.stat span{color:var(--muted);font-size:.85rem}.note{background:var(--card);border-left:4px solid var(--accent);padding:10px 14px;border-radius:6px;margin:12px 0}
.warn{border-left-color:#c77700}.group{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px;margin:16px 0}
.group h2{margin:0 0 2px;font-size:1.05rem}.meta{color:var(--muted);font-size:.85rem;margin-bottom:10px}
.row{display:flex;flex-wrap:wrap;gap:12px}.photo{width:190px;border:2px solid var(--line);border-radius:10px;padding:8px;background:var(--bg)}
.photo.keep{border-color:var(--keep);background:var(--keepbg)}.photo img,.noimg{display:block;width:100%;height:140px;object-fit:contain;border-radius:6px;background:#0001}
.noimg{display:flex;align-items:center;justify-content:center;color:var(--muted);font-size:.8rem}
.badge{display:inline-block;font-size:.72rem;font-weight:700;color:#fff;background:var(--keep);border-radius:99px;padding:1px 8px}
.badge.turn{background:#c77700}.badge.dup{background:var(--muted)}.name{font-weight:600;word-break:break-all;margin-top:6px}.small{color:var(--muted);font-size:.78rem;word-break:break-all}
footer{color:var(--muted);font-size:.85rem;margin-top:32px}
"""


def _e(value: object) -> str:
    return html.escape(str(value), quote=True)


def _photo(m, thumb: str | None) -> str:
    img = f'<img src="{_e(thumb)}" alt="{_e(m.file_name)}">' if thumb else '<div class="noimg">no preview</div>'
    badge = '<span class="badge">KEEP</span>' if m.is_keeper else '<span class="badge dup">duplicate</span>'
    if m.rotation_degrees:
        badge += f' <span class="badge turn">turned copy</span>'
    taken = m.taken_at.strftime("%Y-%m-%d %H:%M") if m.taken_at else "date unknown"
    return (
        f'<div class="photo{" keep" if m.is_keeper else ""}">{img}{badge}'
        f'<div class="name">{_e(m.file_name)}</div>'
        f'<div class="small">{m.width}×{m.height} · {_e(format_bytes(m.size))}<br>{_e(taken)}<br>'
        f'{"best photo of the group" if m.is_keeper else f"{m.distance_to_keeper} bit(s) from the keeper"}'
        f'{f"<br>turn {m.rotation_degrees}° counter-clockwise to match the keeper" if m.rotation_degrees else ""}</div>'
        f'<div class="small" title="{_e(m.path)}">{_e(m.path)}</div></div>'
    )


def render_html(d: ReportData) -> str:
    stats = [
        (str(d.library_photos), "photos in the index"),
        (str(d.groups_total), "groups of matching photos"),
        (str(d.files_removable), "files that could go"),
        (format_bytes(d.bytes_reclaimable), "space that could be freed"),
    ]
    parts = [
        '<!doctype html><html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        f"<title>photos-toolkit report</title><style>{CSS}</style></head><body><main>",
        "<h1>Duplicate and similar photos</h1>",
        f'<p class="sub">Generated {_e(d.created_at.strftime("%Y-%m-%d %H:%M UTC"))} · {_e(d.run["message"])}</p>',
        '<div class="stats">' + "".join(f'<div class="stat"><b>{_e(v)}</b><span>{_e(k)}</span></div>' for v, k in stats) + "</div>",
        '<div class="note">Nothing was deleted or changed. KEEP marks the suggested best photo of each group '
        "(highest resolution, then largest file, then earliest date). It is only a suggestion: look at the "
        "photos before you clean anything up.</div>",
    ]
    if d.run.get("rotations"):
        parts.append('<div class="note">This search also looked for copies that were turned 90, 180 or 270 degrees. '
                     'A photo marked "turned copy" is shown as it is stored; turn it as written to see the match.</div>')
    if d.stale:
        parts.append('<div class="note warn">The library changed after these results were made. Run the search again to refresh them.</div>')
    if len(d.groups) < d.groups_total:
        parts.append(f'<div class="note warn">Showing the first {len(d.groups)} of {d.groups_total} groups (largest savings first).</div>')
    if not d.groups:
        parts.append('<div class="note">No groups to show.</div>')
    for g in d.groups:
        kind = "Exact duplicates" if g.match_type == "exact" else "Look-alike photos"
        extra = " · Takeout album copies (one photo in Google Photos)" if g.album_copy else ""
        parts.append(
            f'<section class="group"><h2>Group {g.group_id} · {kind}</h2>'
            f'<div class="meta">{g.member_count} photos · score {g.score:.2f} · '
            f'{g.reclaimable_files} file(s) / {_e(format_bytes(g.reclaimable_bytes))} could go{extra}</div>'
            '<div class="row">' + "".join(_photo(m, d.thumbs.get(m.photo_id)) for m in g.members) + "</div></section>"
        )
    parts.append("<footer>Created by photos-toolkit. Original photos are never modified or deleted.</footer></main></body></html>")
    return "".join(parts)