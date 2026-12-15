# Finding the best photos

The toolkit can score every photo you have read and show the best ones first, with a plain-words reason for each score.
Photos are only ever **read**: nothing is changed, moved or deleted.

## What the score means (this stage: technical quality)

A score from 0 to 100 made of five parts (the percentages are how much each part counts):

| Part | Counts | What it looks at |
|---|---|---|
| sharpness | 40% | edge detail over a grid of tiles; the sharpest quarter counts, so a sharp subject on a soft background is fine. Blur from movement is recognised and penalised. Also compared with the rest of the folder when it has 20 photos or more. |
| exposure | 25% | blown-out whites, crushed blacks, overall brightness, tonal range |
| noise | 15% | grain in flat areas, and blocky JPEG compression |
| resolution | 10% | megapixels (log scale; a 12 MP photo is not much worse than a 48 MP one) |
| contrast | 10% | how much brightness varies across the picture |

It does **not** judge composition, faces, closed eyes or mood yet. Those layers come in later stages
(composition and colour, then people, then a learned "looks good" score). Treat the list as a shortlist that you finish by eye.

## How to use it

First read a folder (the **Read photos** step, or `photos-toolkit-client scan FOLDER`). Then:

```
photos-toolkit-client rank ~/Pictures/trip              # measure the photos once (reruns are fast: only new or changed photos)
photos-toolkit-client best ~/Pictures/trip              # best first (measures first if needed)
photos-toolkit-client best ~/Pictures/trip --top 10
photos-toolkit-client best ~/Pictures/trip --worst      # blurry, dark photos to look at
photos-toolkit-client best ~/Pictures/trip --min-score 70
photos-toolkit-client explain 42 --folder ~/Pictures/trip    # why photo id 42 scored what it did
photos-toolkit-client stop-rank                         # stop a running measurement (what was done is kept)
```

Use the same `--folder` for `best` and `explain`: sharpness is compared with the other photos in the folder, so the same photo can
score a little differently next to different photos. Without a folder, all read photos are used.

## Good to know

- Measurements are saved in the toolkit's database. They are redone only when a photo changed or the scoring maths was updated.
- A 12-megapixel JPEG takes about 0.1 second to measure; several photos are measured at once.
- Photos that cannot be read are listed and left out of the ranking.
- The exact numbers are starting points. The checklist in a later stage tunes them on your own photos.
