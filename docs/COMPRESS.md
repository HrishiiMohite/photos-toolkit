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

Video compression is the next stage. It needs ffmpeg, which you install yourself (for example `brew install ffmpeg`).
Videos are listed but skipped for now.
