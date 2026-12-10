# End-to-end demo, and a checklist for your real photos

## Part 1: The demo (about 2 minutes, made-up pictures)

It creates 11 pictures with **no byte-identical copies**: one picture in four versions (original, small,
heavily compressed, slightly cropped), another in two versions (PNG and a "messaging app" JPEG) and five unrelated ones.
So the exact search finds nothing, and the automatic mode has to fall back to the similar search.

```bash
cd ~/projects/photos-toolkit
export PHOTOS_TOOLKIT_DATA_DIR=~/photos-toolkit-demo/data      # keeps the demo apart from your real index
# Windows PowerShell: $env:PHOTOS_TOOLKIT_DATA_DIR = "$HOME\photos-toolkit-demo\data"

uv run python scripts/make_demo_photos.py ~/photos-toolkit-demo/photos
uv run photos-toolkit-client scan ~/photos-toolkit-demo/photos
uv run photos-toolkit-client find
uv run photos-toolkit-client report --output-dir ~/photos-toolkit-demo/reports
uv run photos-toolkit-client create-albums --output-dir ~/photos-toolkit-demo/albums
```

Expected:

- **scan:** `Found 11 photo(s): 11 read, 0 already known, 0 failed` and a note that it was read as a plain folder.
- **find:** `No exact duplicates were found, so I continued with a similar-photo search (phash, max_distance 8)`,
  then `2 group(s): 0 exact, 2 similar`. Group 1 has 4 photos (`beach-original.jpg` marked KEEP), group 2 has 2
  (`hills-original.png` marked KEEP). The numbers after each name are the distance: 0 is identical-looking,
  larger means less alike (the cropped version shows 4).
- **report:** a path ending in `.html`. Open it in a browser to see the groups with thumbnails.
- **create-albums:** `PLAN (nothing created yet)`, two folders and 6 new files, and no folders appear.
  Add `--yes` to create them, then look inside `~/photos-toolkit-demo/albums`; the photos in them are links or copies of the originals.

**Optional: the rotation search.** Add `--with-turned-copy` when creating the photos (a new or empty folder is needed):

```bash
uv run python scripts/make_demo_photos.py ~/photos-toolkit-demo/photos --with-turned-copy
uv run photos-toolkit-client scan ~/photos-toolkit-demo/photos
uv run photos-toolkit-client find --mode similar                 # 2 groups: the turned copy is not matched
uv run photos-toolkit-client find --mode similar --rotations     # 3 groups: single-1.jpg is marked "turn 90 degrees"
```

The turned copy is `single-1.jpg` turned 90 degrees by changing its pixels. Photos scanned before the rotation
search existed need `uv run photos-toolkit-client rehash` once. See `docs/ROTATIONS.md`.

On Windows PowerShell, write full paths such as `$HOME\photos-toolkit-demo\photos` instead of `~/...`.

Same thing in the browser: `uv run photos-toolkit-web`, type the demo photos folder, press Scan, then Find.

Same thing through Claude (after `docs/CLAUDE_SETUP.md`): "Scan ~/photos-toolkit-demo/photos and find look-alike photos."

Clean up: delete the `~/photos-toolkit-demo` folder and unset the variable (`unset PHOTOS_TOOLKIT_DATA_DIR`).

## Part 2: The screenshot cropping demo (about 2 minutes, made-up screenshots)

Six made-up files: three phone screenshots with a picture (a text card, a meme-style photo, a photo with a quiet
sky), one screenshot with no picture, and two ordinary landscape photos that must be left alone.

```bash
export PHOTOS_TOOLKIT_DATA_DIR=~/photos-toolkit-demo/data
uv run python scripts/make_demo_screenshots.py ~/photos-toolkit-demo/screenshots
uv run photos-toolkit-client scan ~/photos-toolkit-demo/screenshots
uv run photos-toolkit-client find-screenshots ~/photos-toolkit-demo/screenshots
uv run photos-toolkit-client approve --all-sure
uv run photos-toolkit-client crop --output-dir ~/photos-toolkit-demo/crops
uv run photos-toolkit-client crop --output-dir ~/photos-toolkit-demo/crops --yes
```

Expected:

- **find-screenshots:** `4 look like screenshots. Proposed crops for 3 (2 with clear edges, 1 to check)`. The two
  `IMG_...` photos are not screenshots; the settings screenshot has no picture, so it gets no proposal.
- **approve --all-sure:** approves the quote and meme screenshots. The story is marked CHECK, because the sky is almost
  the colour of the background. Its best guess cuts too much: run `review` or `approve ID --candidate 2` (rows 376-1049 is right).
- **crop (dry run):** `PLAN (nothing written yet)`, two new files. With `--yes`: `Wrote 2 file(s)`.
- The originals in `screenshots` are unchanged; the cropped copies are in `crops`. Open them to compare.

Try the interactive walk-through too: `uv run photos-toolkit-client review`.

## Part 3: Checklist before using your real photos

1. **Back up first.** The toolkit only reads your photos, but a backup is the best protection against everything else.
2. **Start small.** Scan one folder of a few hundred photos before the whole library. Check the groups look right.
3. **Unset the demo variable** (`unset PHOTOS_TOOLKIT_DATA_DIR`) so the real index goes in the standard location. Run `uv run photos-toolkit-client setup` to see where.
4. **Check disk space.** Thumbnails are small (a few KB each, made when you preview or write a report). Copying photos into albums needs the size of those photos.
5. **Choose an output folder outside your photo folders** for albums and reports. Folders inside a scanned folder are refused.
6. **Scan a large library in a terminal, not in a chat.** 50,000 photos can take an hour. A stopped scan resumes where it left off, and a rescan skips unchanged files.
7. **Read the first report** before creating anything. Sort the biggest groups first, and check that the KEEP choice is the one you would keep.
8. **If groups are too loose** (different photos grouped), lower the distance: `find --max-distance 5`. **If look-alikes are missed**, raise it to 10 to 12. Group numbers change with every `find`.
9. **Do a dry run for albums first**, read the plan, then repeat with `--yes`.
10. **Deleting is up to you.** The toolkit has no delete tool. Use the report to decide what to remove, and do it in your photo app or file manager.
11. **Takeout?** Follow `docs/TAKEOUT.md`, including unzipping all parts into one folder.
12. **Turned copies:** photos rotated by changing pixels are found only with `find --rotations` (see `docs/ROTATIONS.md`).
    Run `rehash` once first. Expect a few more false matches and look at every group. Videos are not matched in this version.
13. **Screenshots (docs/SCREENSHOTS.md):** try the demo above first. Start with one small folder. Run `find-screenshots`
    and `review`; look at every **check** item. Use a crops folder outside your photo folders, do the dry run, and
    compare a few cropped files with their originals before doing a big batch.
14. **Keep the originals** until you are happy with the crops. The toolkit never deletes them; remove them yourself.
15. **Proposal ids change** with every `find-screenshots`. Read the id from the newest list.