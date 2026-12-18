# Compressing photos and videos

Compression makes **new, smaller copies**. Your originals are never changed, moved or deleted, and the toolkit
never overwrites a file. When you are happy with the copies, delete the originals yourself.

## How to use it

**On the web page:** open the **Compress** step. Add a folder (everything inside is compressed), single photos and
videos (**Add files…** shows tick-boxes), or type a full path. Choose Gentle, Balanced or Strong (**More choices**
has photo quality, video quality, shrink size, video format, HEIC and the minimum saving), optionally choose the
folder for the new files, and click **Estimate**. **Compress now** unlocks once the estimate matches your settings.
**Stop** keeps the files already made. Nothing is ever replaced; delete originals yourself afterwards.

**In the terminal:**

```
photos-toolkit-client media ~/Pictures/trip                     # what is in the folder, with sizes
photos-toolkit-client compress ~/Pictures/trip                  # plan and estimate only
photos-toolkit-client compress ~/Pictures/trip --yes            # write the new files
photos-toolkit-client compress ~/Pictures/a.jpg ~/Pictures/b.png --preset strong --yes
```

You can give folders (sub-folders included) and single files together. The new files go to the folder you
choose with `--output-dir`, or to the toolkit's own `compressed` folder (`PHOTOS_TOOLKIT_COMPRESSED_DIR`),
with your folder structure copied. A rerun skips files that are already there.

## How strong?

| Preset | Photo quality | Typical saving (rough rule of thumb) |
|---|---|---|
| gentle | 90 | 20-35% |
| balanced (default) | 85 | 35-55% |
| strong | 75 | 55-70% |

`--quality 60-95` sets the photo quality yourself. The plan always shows an estimate made from a few sample
photos of each format, so you see the real numbers for your photos before anything is written.
`--max-side 2000` also shrinks pictures larger than 2000 pixels (the biggest saving, but it changes the size).

## Protecting quality

- A photo that would be less than 10% smaller (`--min-saving`) is left alone.
- Every result is compared with the original. If the picture would visibly change (similarity below 33 dB) it is
  skipped. The result says "invisible change", "very close" or "close" for what was written.
- JPEG keeps its colour detail layout, camera data, colour profile and rotation note. PNG is repacked
  without any change. Lossless WEBP stays lossless.
- HEIC is skipped unless you add `--include-heic`: iPhone HEIC is already efficient and saving it again can
  drop HDR detail.
- The new file gets the original's file time.

## When nothing can be made smaller

A file is only written if the new copy is at least "minimum saving" smaller (default 10%) and, for photos, the
picture does not visibly change. If that is true for **no** file, the estimate and the real run both show
**"Cannot compress. Please select lower compression values."**, list each file as *Skipped* with the reason
(for example "would come out about 50% bigger"), count 0 files as made, and write nothing.
Videos that are already compressed (for example a phone or YouTube H.264 file) often come out *bigger* when
re-encoded at a high quality. Choose a stronger setting: a lower photo quality number, a higher video CRF
number (for example 28 or 30), a smaller maximum size, or a lower "minimum saving".

## Videos

Videos need **ffmpeg**, which you install yourself (macOS `brew install ffmpeg`, Windows `winget install ffmpeg`,
Linux `sudo apt install ffmpeg`). `photos-toolkit-client setup` shows whether it was found. If it is installed
somewhere unusual, set `PHOTOS_TOOLKIT_FFMPEG` to its full path. Without ffmpeg, photos still work and videos are
skipped with a reminder.

```
photos-toolkit-client compress ~/Movies/trip --preset balanced           # plan, estimate and expected time
photos-toolkit-client compress ~/Movies/trip --video-max-height 1080 --yes
photos-toolkit-client stop-compress                                      # from a second terminal; finished files are kept
```

- The video keeps its codec family (H.264 stays H.264, HEVC stays HEVC). `--video-codec h265` makes smaller files
  that older TVs and players may not play; `h264` plays everywhere.
- Quality number (CRF, lower keeps more detail): gentle 20 (H.264) / 24 (H.265), balanced 23 / 26, strong 26 / 29.
  `--video-crf 18-32` sets it yourself. `--video-max-height 1080` also shrinks 4K videos (the biggest saving).
- Kept: creation date, location and other tags, chapters, audio (copied when possible), 10-bit and HLG HDR (as 10-bit HEVC).
  Rotation notes are applied so the picture is upright.
- Skipped on purpose: HDR10 (PQ) and Dolby Vision profile 5 videos (saving them again would change their colours),
  and the short clip of a Live Photo.
- A video that would be less than 10% smaller is left alone (many phone videos are already efficient).
- The estimate encodes a 10-second piece of up to three videos and tells you the expected total time.
  Encoding takes real time: roughly the length of the video or more, depending on your computer.
- Mkv, avi, webm and similar files become .mp4. The new video's length is checked against the original.

## Try it on made-up files first

```
uv run python scripts/make_demo_media.py ~/photos-toolkit-compress-demo
photos-toolkit-client compress ~/photos-toolkit-compress-demo
photos-toolkit-client compress ~/photos-toolkit-compress-demo --yes
```

The folder holds 3 large JPEGs, a PNG and (with ffmpeg) a 4-second video. Expect roughly half the space saved.

## Checklist for your real photos and videos

1. Copy about 20 photos and 2-3 short videos into a test folder. Start there, not with the whole library.
2. Run **Estimate** with Balanced. Check the "expected time" for videos.
3. Click **Compress now** into an empty output folder. Open a few new photos next to their originals, zoomed in.
4. Play the new videos start to finish: sound, date shown in your gallery app, rotation, HDR look.
5. Only if you like the result, run the whole library. Gentle is the safest first choice; try Strong on a copy of one folder to compare.
6. Delete the originals yourself, only after backing up the new files.
