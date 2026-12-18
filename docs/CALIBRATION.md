# Checking the ranking on your own photos (calibration)

The ranking was built and tested on made-up pictures. Real photos differ, so a few numbers (thresholds) may need
adjusting. This page is a checklist: about an hour, once. Nothing in your photo folder is changed.

## 1. Pick a sample

- About **200 photos** that mix: good ones, ordinary ones, a few bad ones (blurry, dark, tilted, eyes closed), photos with
  people, screenshots, and some documents.
- About **10 to 20 videos**, including a few shaky ones and a few steady ones.
- Put **copies** in one folder, for example `~/Pictures/sample-200`. (The check only reads; copies just keep things tidy.)

## 2. Turn on the optional parts you use

Set these in the terminal you will use (see docs/CLIP.md, docs/AESTHETIC.md, docs/PEOPLE.md):

```
export PHOTOS_TOOLKIT_CLIP_MODEL=~/photos-toolkit-models/clip-image.onnx
export PHOTOS_TOOLKIT_AESTHETIC_MODEL=~/photos-toolkit-models/aesthetic-head.pth
export PHOTOS_TOOLKIT_FACE_MODEL=~/photos-toolkit-models/face_landmarker.task
```
The report says at the top which parts were on. Files already in the toolkit's models folder are found automatically.

## 3. Run the check

```
cd ~/projects/photos-toolkit
uv run python scripts/calibrate_ranking.py ~/Pictures/sample-200
open ~/photos-toolkit-calibration/summary.md
```
(On Windows use `start`, on Linux `xdg-open`.) The first run measures everything and takes a few minutes; later runs
reuse the saved measurements. Results go to `~/photos-toolkit-calibration/`: `summary.md` (read this), `photos.csv` and
`videos.csv` (every score).

## 4. Go through the report

| Section | What to do | If it looks wrong |
|---|---|---|
| Scores spread | Final scores should cover a wide range, not sit within 20 points | Send me `photos.csv` |
| Problem labels | "blurry", "dark" etc. on more than ~30% of photos is too many | Note which label and send me the report |
| Learned looks score | Compare the suggested AES_LOW / AES_HIGH with the current ones | If clearly different, change `AES_LOW, AES_HIGH` in `features/rank/scoring.py` |
| People: eyes | Open the 12 listed photos. Count real closed eyes | Mostly open eyes: raise `EYES_CLOSED_BLINK` (e.g. 0.8). Real blinks missing: lower it |
| Videos | Open the 5 shakiest and 5 steadiest clips | Steady clips punished: raise `SHAKE_FREE`. Shaky clips not punished: lower `SHAKE_BAD` (`features/rank/video_scoring.py`) |
| Best 10 / Worst 10 | Do you agree? | Write down the photos you disagree with and why |

## 5. Compare with your own opinion (best test)

Make a folder with three sub-folders and copy **30 to 60** photos into them by your own judgement
(you do not need to label all 200; include some videos if you like):

```
~/labels/good     photos you would post or keep
~/labels/ok       fine, nothing special
~/labels/bad      you would not post or keep
```
Run again with the labels (the photos are already measured, so this is fast):

```
uv run python scripts/calibrate_ranking.py ~/Pictures/sample-200 --labels ~/labels
```
The report then shows, for each goal, how often a "good" photo outscores a "bad" one. **80% or more is good.** Below 65%,
send me `photos.csv` and the labels folder names and we change the weights together. (A CSV with the columns
`file,label` works too.)

## 6. Keep the result

Edit the numbers in the files named above, run `uv run pytest -q`, and commit. These thresholds are applied to the
saved measurements, so your photos do not need to be measured again: just run the check (or the web page) once more.

## Common problems

- **"The report folder must be separate from the photo folder":** choose another `--out`.
- **A model shows OFF in the report:** the variable is not set in this terminal, or the file path is wrong. Run
  `uv run photos-toolkit-client clip-check` (or `people-check`, `aesthetic-check`).
- **Videos could not be measured:** ffmpeg is not installed (`brew install ffmpeg`).
- **No labelled photos matched:** labels use file names; make sure the names match those in your sample folder.
