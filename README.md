# photos-toolkit

![CI](https://github.com/YOUR-USER/photos-toolkit/actions/workflows/ci.yml/badge.svg)

An extensible toolkit for photo libraries. The first feature finds **exact duplicates** and
**look-alike photos** (resized, re-compressed, slightly cropped, converted between JPEG/PNG/WEBP/HEIC)
in any folder of photos or an unzipped Google Takeout export, shows them side by side, and can gather
them into album folders or a report.

It can also convert formats, turn photos, and **compress photos and videos** into smaller new copies
(see [docs/COMPRESS.md](docs/COMPRESS.md); videos need ffmpeg).
It can also **rank photos by quality** to find the best ones (see [docs/RANK.md](docs/RANK.md); to tune it on your own photos see [docs/CALIBRATION.md](docs/CALIBRATION.md)).

**Your original photos are never modified, moved or deleted.** The toolkit only reads them. Everything
it writes (its index, thumbnails, albums, reports) is new files in folders you can see and choose.

## What is in the box

| Part | Package | Command | What it is |
|---|---|---|---|
| MCP server | `photos_toolkit_mcp_server` | `photos-toolkit-server` | The engine, speaking the Model Context Protocol over stdio. AI assistants and the other two parts use it. |
| MCP client and CLI | `photos_toolkit_mcp_client` | `photos-toolkit-client` | Terminal commands (`scan`, `find`, ...) and a Python client for scripts. |
| Web app | `photos_toolkit_user` | `photos-toolkit-web` | A local web page: scan, find, thumbnails side by side, albums and reports. |

## Quick start

You need [uv](https://docs.astral.sh/uv/) (it installs Python 3.12 for you). Works on macOS, Windows and Linux.

```bash
git clone https://github.com/YOUR-USER/photos-toolkit.git
cd photos-toolkit
uv sync --extra dev

uv run photos-toolkit-client setup                 # checks that everything is in place
uv run photos-toolkit-web                          # opens the web page at http://127.0.0.1:8765
```

Or in the terminal:

```bash
uv run photos-toolkit-client scan ~/Pictures/my-photos     # a plain folder, or a Google Takeout folder
uv run photos-toolkit-client find                          # exact duplicates, then look-alikes
uv run photos-toolkit-client create-albums                 # asks where, shows a plan, then asks y/N
uv run photos-toolkit-client report --output-dir ~/Documents/photo-reports
uv run photos-toolkit-client --help
```

Step-by-step instructions for non-programmers are in [docs/USER_GUIDE.md](docs/USER_GUIDE.md).

## Which folders work

- **A plain folder** of JPEG, PNG, WEBP or HEIC photos (sub-folders included). This is the normal case.
- **An unzipped Google Takeout** export: the `.json` files give real dates and original names, and
  Takeout's album copies (one photo stored in a year folder and in an album) are recognised and hidden,
  because Google Photos shows them as one photo.
- Videos are skipped in this version.

## How matching works

1. **Exact:** identical files (same SHA-256).
2. **Similar:** 64-bit perceptual hashes (pHash, dHash) that differ in at most `max_distance` bits
   (default 8). Lower is stricter. `method=both` requires both hashes to agree.
3. **Auto** (default) runs the exact search and, only if it finds nothing, continues with the similar
   search and says so.
4. The suggested **keeper** of each group is the photo with the highest resolution, then the largest
   file, then the earliest date. It is only a suggestion.

Photos that were rotated by editing their pixels (rather than by the EXIF orientation tag) are only
matched with the **rotation search**: `find --rotations` (tool option `rotations=true`). It also compares every
photo turned 90, 180 and 270 degrees, marks such members "turn N degrees counter-clockwise to match", is a little
slower and gives more candidates to review. Photos scanned before this existed need `rehash` once.
100,000 photos are searched in seconds.

## Tools, resources and prompts

| Tool | What it does |
|---|---|
| `system_check_setup`, `system_bootstrap` | Check or create the toolkit's folders and database |
| `library_scan_folder`, `library_get_status` | Read photos into the index (incremental, resumable); show what is indexed |
| `library_rehash_photos` | Add rotation fingerprints to photos scanned earlier (needed for the rotation search) |
| `match_find_groups`, `match_list_groups` | Find and page through groups of matching photos |
| `match_preview_group`, `match_estimate_savings` | Look at one group with thumbnails; estimate the space involved |
| `match_check_clip_model` | Check the optional CLIP model setup (see [docs/CLIP.md](docs/CLIP.md)) |
| `albums_suggest`, `albums_create_local` | Plan album folders; create them (`dry_run` first, then `confirm`) |
| `reports_export` | Write an HTML, CSV or JSON report |
| `edit_find_screenshots` | Find phone screenshots and propose crops to their picture (proposals only: nothing is cropped) |
| `edit_list_proposals` | List the crop proposals and whether each is proposed, approved, rejected or applied |
| `edit_preview_crop` | Before/after pictures of a crop (nothing is written) |
| `edit_update_proposal` | Approve, reject or adjust proposals (records your decision only) |
| `edit_apply_crops` | Write the approved crops as NEW files (dry run by default; needs `dry_run=false` and `confirm=true`) |

Resources: `photo://library/stats`, `photo://system/diagnostics`, `photo://match/group/{group_id}`,
`photo://reports/latest`. Prompts: `match_review_groups`, `albums_organize_by_similarity`,
`library_monthly_cleanup`, `edit_crop_screenshots`.

To use the server from Claude, register it once; the tested steps for Claude Code and Claude Desktop are in
[docs/CLAUDE_SETUP.md](docs/CLAUDE_SETUP.md). For Claude Code:

```bash
claude mcp add --scope user photos-toolkit -- uv run --directory /FULL/PATH/TO/photos-toolkit photos-toolkit-server
```

Other guides: [cropping screenshots](docs/SCREENSHOTS.md), [Google Takeout export](docs/TAKEOUT.md) and the
[end-to-end demo and real-data checklist](docs/DEMO.md) (`scripts/make_demo_photos.py` and `scripts/make_demo_screenshots.py` make safe practice folders).

## Where things go (and how to change it)

The toolkit's index, thumbnails and logs are kept in your system's standard app folders (run
`photos-toolkit-client setup` to see them). Albums and reports go where **you** choose: pass
`--output-dir` on the command line, fill the folder field in the web page, or pass `output_dir` to the tool.
If you do not, these settings apply:

| Environment variable | Meaning | Default |
|---|---|---|
| `PHOTOS_TOOLKIT_DATA_DIR` | Everything below, in one folder | system app-data folder |
| `PHOTOS_TOOLKIT_CACHE_DIR`, `_LOG_DIR` | Thumbnails and models, logs | inside the data folder or system folders |
| `PHOTOS_TOOLKIT_ALBUMS_DIR` | Default folder for album folders | `<data>/albums` |
| `PHOTOS_TOOLKIT_BEST_DIR` | Default folder for copies of the best photos | `<data>/best` |
| `PHOTOS_TOOLKIT_FACE_MODEL` | The `face_landmarker.task` file for judging people (optional, see [docs/PEOPLE.md](docs/PEOPLE.md)) | `<cache>/models/face_landmarker.task` |
| `PHOTOS_TOOLKIT_AESTHETIC_MODEL` | The aesthetic head file for the learned "looks good" score (optional, see [docs/AESTHETIC.md](docs/AESTHETIC.md)) | `<cache>/models/aesthetic-head.pth` |
| `PHOTOS_TOOLKIT_CROPS_DIR` | Default folder for cropped screenshot copies | `<data>/crops` |
| `PHOTOS_TOOLKIT_CLIP_MODEL` | Full path of the CLIP image model (.onnx) you downloaded | `clip-image.onnx` in the models folder |
| `PHOTOS_TOOLKIT_REPORTS_DIR` | Default folder for reports | `<data>/reports` |
| `PHOTOS_TOOLKIT_THUMB_SIZE`, `_BATCH_SIZE`, `_LOG_LEVEL` | Thumbnail size, scan batch size, log detail | 256, 200, INFO |
| `PHOTOS_TOOLKIT_WEB_PORT` | Port of the web page | 8765 |

An output folder inside a folder you scanned is refused, so the next scan does not mistake the new
files for photos.

## Safety rules

- The toolkit never writes to, moves or deletes your photos. It has no delete tool.
- Creating albums needs `dry_run=false` **and** `confirm=true`; existing files are never overwritten.
- The web page listens on `127.0.0.1` only and refuses requests from other web pages.
- Everything shown in the page (file names, paths) is displayed as text, never as HTML.

## Development

```bash
uv sync --extra dev --extra clip     # the clip extra lets the CLIP tests run (they are skipped without it)
uv run pytest -q                      # about a minute; some tests start a real server process
uv run mcp dev dev_server.py          # the MCP Inspector (needs Node.js)
```

- Layout: `src/photos_toolkit_mcp_server/` (`core/`, `sources/`, `features/<area>/`),
  `src/photos_toolkit_mcp_client/`, `src/photos_toolkit_user/`, `tests/`, `docs/`.
- To add a feature (the empty `edit` feature is a ready-made place to start), follow
  [docs/ADDING_A_FEATURE.md](docs/ADDING_A_FEATURE.md). The tests enforce the naming rules.
- GitHub Actions runs the tests on Ubuntu, macOS and Windows for every push and pull request
  (`.github/workflows/ci.yml`).
- Commit `uv.lock`: CI installs with `--locked` and fails if it is out of date. After changing
  dependencies in `pyproject.toml`, run `uv lock` and commit the result.

## Known limits

- Photos rotated by changing their pixels are only matched with the rotation search (`find --rotations`).
- EXIF dates carry no time zone and are treated as UTC.
- `method=clip` (AI-based matching) cannot be used yet: the model setup and `clip-check` are ready (see [docs/CLIP.md](docs/CLIP.md)), the matching itself comes in the next stages.
- Creating album folders with symbolic links needs Developer Mode on Windows; otherwise copies are made.
