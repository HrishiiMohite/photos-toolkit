# Finding photos that were turned (rotation search)

Some photos exist twice, once upright and once turned by 90, 180 or 270 degrees: a messaging app that saved the
picture sideways, a scanner, an editor that turned the pixels. The normal search compares how a picture looks,
and a turned picture looks completely different, so it is not matched. The **rotation search** also compares every
photo turned 90, 180 and 270 degrees.

Photos turned only by the camera's EXIF orientation tag are already handled: the toolkit applies the tag before
comparing.

## Use it

```bash
uv run photos-toolkit-client rehash                       # once, for photos scanned before this feature
uv run photos-toolkit-client find --mode similar --rotations
```

In the browser: tick **Also find turned copies** next to the Find button. Through Claude: say that some photos may
have been rotated, and the `match_review_groups` prompt will search with `rotations=true`.

`status` tells you when photos lack the extra fingerprints ("no rotation fingerprints"). New scans always make them.

## Reading the result

A member that only matches after being turned is marked:

```
KEEP  single-1-turned.jpg  480x640  ...
      single-1.jpg         640x480  ...  [turn 90 degrees counter-clockwise to match]
```

"Turn N degrees counter-clockwise" is what you would do to THAT photo to make it look like the KEEP photo. The
keeper is chosen by the usual rules (resolution, size, date), so it can be the sideways one. The HTML report shows
a "turned copy" label, the CSV has a `turn_degrees_to_match` column and the JSON has `rotation_degrees`.

## Things to know

- Four versions of each photo give about four times as many chances to match by accident: look at each group. If
  there are too many wrong ones, lower the distance (`--max-distance 5`).
- It is off by default and a little slower than the normal search.
- A photo without the extra fingerprints can only match as it is. The results say how many that applies to.
- Exact mode ignores `--rotations` (it compares file contents).
- Thumbnails show the photo as it is stored, not turned.
- The toolkit only finds and reports. It never turns, moves or deletes your files.