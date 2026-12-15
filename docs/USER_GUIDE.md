# photos-toolkit user guide

photos-toolkit finds duplicate and look-alike photos in a folder, shows them side by side, and can
gather them into album folders or a report. **It never modifies, moves or deletes your original
photos.** Cleaning up is always done by you.

## 1. Start it

```bash
cd ~/projects/photos-toolkit
uv run photos-toolkit-web
```

Your browser opens at <http://127.0.0.1:8765>. Press Ctrl+C in the terminal to stop it. Options:

| Option | What it does |
|---|---|
| `--port 9000` | Use another port (or set `PHOTOS_TOOLKIT_WEB_PORT`) |
| `--no-browser` | Do not open the browser |
| `--data-dir /some/folder` | Keep the toolkit's data (its index) somewhere else |

The page is only reachable from this computer.

## 2. Which photos work

- **A plain folder** of JPEG, PNG, WEBP or HEIC photos, with any sub-folders. This is the normal case.
- **An unzipped Google Takeout** folder. The toolkit then also uses the `.json` files next to the photos
  for the real dates. The Takeout "album copies" (the same photo stored in a year folder and in an
  album) are hidden by default, because Google Photos shows them as one photo.
- Videos are skipped.

## 3. The page, step by step

1. **Read your photos.** Type the full path of the folder (browsers cannot hand a folder path to a page,
   so paste it, or click **Browse…** to pick it from a list of your folders). Click
   *Scan folder*. The first time can take a while; try *Limit* = 50 first on a big library. Scanning
   again later only reads new or changed photos.
2. **Find duplicates.**
   - *Mode:* **Auto** looks for exact copies and, if there are none, continues with similar photos.
     **Exact** finds identical files only. **Similar** finds photos that look alike: resized,
     re-compressed, slightly cropped, converted between formats.
   - *Threshold:* how many of 64 hash bits may differ. Lower is stricter, higher finds more but with
     more false matches. 8 is a good start.
   - Each group shows thumbnails side by side. **KEEP** (green) is the suggested best photo: highest
     resolution, then largest file, then earliest date. It is only a suggestion.
3. **Albums and reports.**
   - *Album folders:* one folder per group, holding links to the photos. Choose where they go in the
     *Albums folder* box, or leave it empty for the toolkit's own folder. **Dry run is on by default**:
     *Preview albums* shows what would be created and changes nothing. To create the folders, untick
     *Dry run*, then click *Confirm and create albums* and answer the question. Folders inside the
     folder you scanned are refused, so the next scan does not mistake them for photos.
   - *Report file:* an HTML page with the pictures, a CSV for Excel or Sheets, or JSON. Choose the
     folder, or leave it empty. *Open the latest report* shows it in the browser.

The **command box** at the top runs the same commands as the terminal (`status`, `find --mode similar`,
`tools`, ...). The buttons below it are shortcuts for the common ones.

## 4. Links, hard links and copies in albums

Albums try three ways to put a photo in a folder: a **symbolic link** (takes no space; it breaks if you
move the original), then a **hard link** (no space; same drive only), then a **copy** (uses space but
stands alone). On Windows, symbolic links need Developer Mode, otherwise copies are made.

## 5. The terminal version

```bash
uv run photos-toolkit-client scan ~/Pictures/photos
uv run photos-toolkit-client find
uv run photos-toolkit-client create-albums          # asks where, shows a plan, then asks y/N
uv run photos-toolkit-client report --output-dir ~/Documents/photo-reports
uv run photos-toolkit-client --help
```

## Photos that were turned

A copy that was rotated by changing its pixels (for example by a messaging app or a scanner) looks completely
different to the normal search. Tick **Also find turned copies** on the page, or use `find --rotations` in the
terminal. Photos scanned earlier need `rehash` once. Details: [docs/ROTATIONS.md](ROTATIONS.md).

## Cropping screenshots

To cut phone screenshots down to just the picture (new files; originals untouched), see
[docs/SCREENSHOTS.md](SCREENSHOTS.md). In the page it is the card **4. Crop screenshots**; in the terminal use
`find-screenshots`, `review` and `crop`.

## Converting formats

On the **Fix photos** step, tick the formats you want to convert (HEIC by default), choose JPEG, PNG or
WEBP, and click **Preview**. The preview lists every new file; nothing is written. Click **Convert now** to
make them. Your originals are never changed, and an existing file is never overwritten (a name that is
taken becomes `name (2).jpg`). The date, camera and place details and the colour profile are kept, the
picture is turned upright, and the new file has the same file time as the original. Transparent pictures
turn white when made into JPEG. In the terminal: `photos-toolkit-client convert --from heic --to jpeg`
(add `--yes` to write). New files go to the folder you choose, or the toolkit's `converted` folder
(`PHOTOS_TOOLKIT_CONVERTED_DIR`).

## Turning photos

On the **Fix photos** step, click **Show photos** (optionally after choosing a folder). Each photo has two
arrows; the picture turns on screen so you see the result first. You can also tick the box that fixes every
photo saved sideways (photos that carry a "turn me" note, which some programs ignore). Click **Preview**, then
**Turn now**. The turned photos are new files; your originals are never changed. JPEG files are saved again at
quality 95 (a very small loss, usually invisible), HEIC photos are saved as JPEG, and the date and camera details are kept.
In the terminal: `photos-toolkit-client photos` lists photo ids, then
`photos-toolkit-client rotate --turns 12:90,15:270` (add `--yes` to write) or `rotate --straighten`.

## Fixing dates

Some photos (WhatsApp images, screenshots, scans) have no date in their camera data, so galleries sort them wrongly.
On the **Fix photos** step, click **Find dates**. The toolkit suggests a date from the file name, for example
`IMG_20240105_143022.jpg` or `Screenshot_2024-01-05-14-30-22.png` (a name without a time gets 12:00). Tick the dates that are
right, change any date by typing, click **Preview**, then **Write dates now**. Each result is a new copy; your originals are never
changed. A JPEG copy is the exact same picture (no new compression), a PNG copy is saved without loss, and the copy's file time is
set to the date too. HEIC and WEBP cannot be changed this way: convert them to JPEG first. "Also guess from the file time" adds weak guesses
(unticked by default, because the file time is often the day the file was copied). In the terminal:
`photos-toolkit-client dates` lists suggestions, then `fix-dates --use-file-names --yes` or `fix-dates --dates 12=2024-01-05T14:30:22 --yes`.
New files go to the same folder as converted photos (`PHOTOS_TOOLKIT_CONVERTED_DIR`).

## Compressing photos and videos

On the **Compress** step, add folders or single files, choose Gentle, Balanced or Strong, and click **Estimate**
(nothing is written). Then click **Compress now**. The smaller copies go to the folder you choose (or the toolkit's
`compressed` folder, `PHOTOS_TOOLKIT_COMPRESSED_DIR`); your originals are never changed, and you delete them yourself
later. Videos need ffmpeg installed. See [COMPRESS.md](COMPRESS.md) for details and a checklist for your real files.
In the terminal: `photos-toolkit-client compress FOLDER` (add `--yes` to write).

## 6. When something goes wrong

| What you see | What to do |
|---|---|
| `Folder not found` | Check the path and that the drive is connected |
| `port 8765 is already in use` | The app is already running, or use `--port` |
| Empty index message | Run step 1 first |
| `Group N was not found` | Groups belong to the latest search. Search again |
| `output_dir must be a full path` | Type a full path (or click **Browse…** on the web page) |
| `inside a photo folder you scanned` | Choose an albums or reports folder outside your photos |
| A thumbnail says *no preview* | The file was moved or deleted after the scan, or cannot be read |
| Page says the server stopped | Close the terminal window and start `photos-toolkit-web` again |

## 7. What is stored where

The index (a small database), thumbnails and logs live in the toolkit's data folder (`setup` shows
it). Delete that folder to start over; your photos are not in it. Albums and reports go where you
chose.
