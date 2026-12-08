# Feature: edit

Edits photos, always by writing a NEW file. First job: crop phone screenshots to the picture.

## Status

| Stage | What | State |
|---|---|---|
| E1 | `detect.py`: finds the picture inside a screenshot (pure Pillow + numpy); `models.py`: `CropCandidate` | done |
| E2 | Pick out which scanned photos are screenshots; store proposals; tool `edit_find_screenshots` | done |
| E3 | `review.py`, `apply.py`, `crop.py`; tools `edit_list_proposals`, `edit_preview_crop`, `edit_update_proposal`, `edit_apply_crops` (needs `dry_run=false` AND `confirm=true`); migration v5; `PHOTOS_TOOLKIT_CROPS_DIR` | done |
| E4 | Client: `approve`, `reject`, `undo`, interactive `review`; prompt `edit_crop_screenshots` | done |
| E5 | Web page card "4. Crop screenshots" (box overlay, before/after, approve, alternatives, fine-adjust, dry run + confirm) | done |
| E6 | Docs, CI, demo, real-data checklist | done (see `docs/SCREENSHOTS.md`) |


Registered tools: `edit_find_screenshots`, `edit_list_proposals`, `edit_preview_crop`, `edit_update_proposal`, `edit_apply_crops`.
Only `edit_apply_crops` writes image files, and only new ones, in the crops folder.

## Rules for this feature

1. **Never modify an original.** Edits write a NEW file (into an output folder the person chooses, using
   `core/outputs.py`) and leave the original untouched.
2. **Safe by default.** Anything that writes needs `dry_run=True` by default and `confirm=True` to run,
   like `albums_create_local`.
3. **Tool names** use the `edit_` prefix: `edit_<action>_<object>`.
4. Follow `docs/ADDING_A_FEATURE.md`: `tools.py`, `service.py`, `models.py`, tests, and one line in
   `features/__init__.py` (the name `edit` is already listed).

## Checking the cropper against your own crops

`scripts/score_crop_detector.py` compares the detector with crops you made by hand:

```bash
uv run python scripts/score_crop_detector.py ~/crop-samples      # Photo1.jpg next to Photo1_copy.jpg
```

## Ideas for later

- `edit_rotate_photo`, `edit_fix_dates`, `edit_convert_format` (HEIC to JPEG copies)