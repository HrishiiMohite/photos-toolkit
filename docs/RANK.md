# Finding the best photos

The toolkit can score every photo you have read and show the best ones first, with a plain-words reason for each score.
Photos are only ever **read**: nothing is changed, moved or deleted.

## What the score means (this stage: technical quality + composition and colour)

A score from 0 to 100. **Technical quality counts 60%** and **composition and colour 40%**. Each has its own parts
(the percentages are how much each part counts inside its group).

### Technical quality

| Part | Counts | What it looks at |
|---|---|---|
| sharpness | 40% | edge detail over a grid of tiles; the sharpest quarter counts, so a sharp subject on a soft background is fine. Blur from movement is recognised and penalised. Also compared with the rest of the folder when it has 20 photos or more. |
| exposure | 25% | blown-out whites, crushed blacks, overall brightness, tonal range |
| noise | 15% | grain in flat areas, and blocky JPEG compression |
| resolution | 10% | megapixels (log scale; a 12 MP photo is not much worse than a 48 MP one) |
| contrast | 10% | how much brightness varies across the picture |

### Composition and colour (measured without any AI model)

| Part | Counts | What it looks at |
|---|---|---|
| subject | 30% | is there one clear thing that stands out from its surroundings (a saliency map: what the eye goes to first) |
| placement | 25% | is that subject on a third, or centred on purpose, instead of jammed against an edge or corner |
| horizon | 15% | are the strongest near-level or near-upright lines straight; about 3 degrees of tilt already costs points |
| colour | 15% | colourful but not garish, no strong colour cast, harmonious hues. Black and white counts as a style, not a fault |
| balance | 10% | is the visual weight spread across the frame (a subject on a third is allowed to be off-centre) |
| clutter | 5% | how busy the background is |

### Screenshots and document pages

Screenshots, receipts and photographed pages are rarely "best photos". They are recognised (file name, shape, an
almost-white page with dark text lines) and **capped at a score of 25**, so they sink to the bottom of the list. The reason
is shown, for example `screenshot` or `document page`.

### Crop fit

Social apps show a photo as a 4:5 portrait or a square. **Crop fit** (0-100) checks whether the subject still fits inside
the better of those two crops. A subject that spreads across a wide picture scores low.

## Goals: what "best" is for

The same measurements serve every goal, so switching goals is instant. A goal only changes how much each group counts:

| Goal | technical | composition | crop fit | Use it for |
|---|---|---|---|---|
| `post_online` (default) | 30 | 40 | 10 | photos that look good and crop well for sharing |
| `keep_memories` | 35 | 25 | - | keeping the sharp, well-exposed photos of an event |
| `technical_only` | 100 | - | - | finding blurry, dark, noisy photos |
| `custom` | you choose | | | `--weights technical=70,composition=30,cropfit=0` |

The shares are shown to add up to 100 over what is measured today. People (eyes open, smiles) and a learned "looks good" score
are planned: they will take their share of these goals when they arrive. Screenshots and documents stay capped low in every goal.

## One best photo per look-alike group

Run `find` (duplicates and similar photos) first, then add `--one-per-group`: each group of look-alikes shows only its
best photo, with "best of N look-alikes" next to it. If you read new photos after the last `find`, you get a reminder to run it again.

## Copy the best photos

`copy-best` copies the top photos into a **new** folder as numbered copies (`001_name.jpg`, `002_name.jpg` ...), best first.
Originals are never changed or moved, existing files are never overwritten, and the folder must be outside every folder you
read. Without `--yes` it only shows the plan.

## How to use it

First read a folder (the **Read photos** step, or `photos-toolkit-client scan FOLDER`). Then:

```
photos-toolkit-client rank ~/Pictures/trip              # measure the photos once (reruns are fast: only new or changed photos)
photos-toolkit-client best ~/Pictures/trip              # best first (measures first if needed)
photos-toolkit-client best ~/Pictures/trip --top 10
photos-toolkit-client best ~/Pictures/trip --worst      # blurry, dark photos to look at
photos-toolkit-client best ~/Pictures/trip --min-score 70
photos-toolkit-client best ~/Pictures/trip --goal keep_memories
photos-toolkit-client best ~/Pictures/trip --weights technical=70,composition=30
photos-toolkit-client best ~/Pictures/trip --one-per-group      # after: photos-toolkit-client find
photos-toolkit-client copy-best ~/Pictures/trip --top 10        # shows the plan
photos-toolkit-client copy-best ~/Pictures/trip --top 10 --yes --output-dir ~/Pictures/best-of-trip
photos-toolkit-client explain 42 --folder ~/Pictures/trip    # why photo id 42 scored what it did (add --goal to match 'best')
photos-toolkit-client stop-rank                         # stop a running measurement (what was done is kept)
```

Use the same `--folder` for `best` and `explain`: sharpness is compared with the other photos in the folder, so the same photo can
score a little differently next to different photos. Without a folder, all read photos are used.

## Good to know

- Measurements are saved in the toolkit's database. They are redone only when a photo changed or the scoring maths was updated.
- A 12-megapixel JPEG takes about 0.1 second to measure; several photos are measured at once.
- Photos that cannot be read are listed and left out of the ranking.
- The exact numbers are starting points. The checklist in a later stage tunes them on your own photos.
