# Compressing photos (and videos, next stage)

Compression makes **new, smaller copies**. Your originals are never changed, moved or deleted, and the toolkit
never overwrites a file. When you are happy with the copies, delete the originals yourself.

## How to use it

Terminal:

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
