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

## People (optional)

With the optional face model, **people** are judged too: eyes open, smiles, faces not cut off by the edge. See
[PEOPLE.md](PEOPLE.md) for setup. Without the model, ranking works as before.

## Learned "looks good" score (optional)

With the optional CLIP model and an aesthetic head, a learned score joins the mix. See [AESTHETIC.md](AESTHETIC.md).

## Goals: what "best" is for

The same measurements serve every goal, so switching goals is instant. A goal only changes how much each group counts:

| Goal | technical | composition | looks (learned) | crop fit | people | Use it for |
|---|---|---|---|---|---|---|
| `post_online` (default) | 30 | 15 | 25 | 10 | 20 | photos that look good and crop well for sharing |
| `keep_memories` | 35 | 10 | 15 | - | 40 | keeping the good photos of an event, with everyone's eyes open |
| `technical_only` | 100 | - | - | - | - | finding blurry, dark, noisy photos |
| `custom` | you choose | | | | | `--weights technical=70,composition=30,aesthetic=0,cropfit=0,people=0` |

A group that cannot be measured for a photo is left out for that photo and the other shares are spread over what is measured:
no one in the picture or no face model leaves out people; **no learned score gives its share to composition**, so without the optional
files the results are exactly as if composition counted 40 (post online) or 25 (keep memories).
Screenshots and documents stay capped low in every goal.

## One best photo per look-alike group

Run `find` (duplicates and similar photos) first, then add `--one-per-group`: each group of look-alikes shows only its
best photo, with "best of N look-alikes" next to it. If you read new photos after the last `find`, you get a reminder to run it again.

## Copy the best photos

`copy-best` copies the top photos into a **new** folder as numbered copies (`001_name.jpg`, `002_name.jpg` ...), best first.
Originals are never changed or moved, existing files are never overwritten, and the folder must be outside every folder you
read. Without `--yes` it only shows the plan.

## Videos

Videos are ranked straight from folders or files on this computer. They do not need to be read into the photo index first.
It needs **ffmpeg** (the same one used for compressing videos). Nothing is written next to your videos.

For each video the toolkit takes up to 8 pictures spread over the clip and judges them like photos (technical quality,
composition, crop fit, mixed by your goal). The video's score is the average of its **better half** of frames, so one blurry
moment does not sink a good clip. Then points come off for:

- **camera shake** (up to 30 points): the picture is tracked over two short stretches, and only jitter counts. A smooth pan or a
  slow walk is not penalised.
- **very short** clips (under 2 seconds)
- **black or very dark stretches**

Each result also shows the **best moment** (the best-looking frame), and `copy-best-videos --what frames` saves that frame as a
full-size JPEG, so a good clip also gives you a good still picture.

```bash
photos-toolkit-client rank-videos ~/Movies/trip                     # measure (saved, so the next run is instant)
photos-toolkit-client best-videos ~/Movies/trip --goal keep_memories
photos-toolkit-client best-videos ~/Movies/trip --worst --top 5     # the weakest clips, to review or delete yourself
photos-toolkit-client copy-best-videos ~/Movies/trip --top 3 --what both            # shows the plan
photos-toolkit-client copy-best-videos ~/Movies/trip --top 3 --what both --yes --output-dir ~/Movies/best-of-trip
```

The output folder must be outside the folders you are ranking. Results are kept by file path, so moving a video measures it again.
HDR videos are measured from the standard-range picture ffmpeg makes, so their colours look flatter than on a phone.
People (faces) are not judged in videos yet.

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


## On the web page: the "Best photos" step

1. Open **Best photos**, choose a folder (Browse… or type the path) and what "best" is for: *Posting online*,
   *Keeping memories* or *Technical quality only*.
2. Click **Find the best**. The folder is read, photos are measured (and videos too, if ffmpeg is installed and the
   folder has videos). A progress bar shows the work and **Stop** keeps what is done. Measurements are saved, so the
   next run on the same folder is fast.
3. **Results** has two tabs, *Photos* (a grid with a picture, a score bar from 0 to 100, short problem labels and a
   "Why this score" box) and *Videos* (a list with the best moment of each). **Best** shows the highest scores
   first; **Needs a look** shows the lowest first, so you can check blurry or dark ones before keeping them.
4. **Copy the best** makes numbered copies of the top N photos (or videos) in a new folder. **Preview** shows the
   list first; **Copy now** asks once more and then copies. Originals are never moved or changed. "Only the best of
   each set of look-alike photos" needs the *Find duplicates* step to have been run on those photos; without it
   every photo counts.

The scores are a shortlist, not a verdict: the final choice is yours.

To check the scores and thresholds against your own photos, follow [the calibration checklist](CALIBRATION.md).
