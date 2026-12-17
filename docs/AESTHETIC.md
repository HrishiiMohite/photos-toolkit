# A learned "does it look good" score (optional)

Technical quality and composition are measured with ordinary maths. This optional extra adds a **learned** score: an AI trained
on photos that many people rated. It picks up what rules miss (a pleasing scene, light, mood) and what rules get wrong, so it
counts alongside the rest and never alone (unless you ask with `--weights aesthetic=1`).

It needs two files you download yourself. **The toolkit never downloads anything.**

1. The **CLIP image model**, the same file used for CLIP matching. If you already followed [CLIP.md](CLIP.md) and
   `clip-check` says ready, you have it.
2. A small **aesthetic head** for CLIP ViT-B/32: LAION's `sa_0_4_vit_b_32_linear.pth` (a few KB, MIT license). It is a single
   layer that turns CLIP's 512 numbers for a picture into one score of roughly 1 to 10.

## 1. Install onnxruntime and set up CLIP

```bash
cd ~/projects/photos-toolkit
uv sync --extra dev --extra clip
uv run photos-toolkit-client clip-check          # must say: CLIP is ready.
```

## 2. Download the aesthetic head

It is published in the LAION-AI `aesthetic-predictor` repository on GitHub (search for "LAION-AI aesthetic-predictor" and open
the file `sa_0_4_vit_b_32_linear.pth`, then press the download button). From a terminal:

```bash
curl -L -o ~/photos-toolkit-models/aesthetic-head.pth \
  https://github.com/LAION-AI/aesthetic-predictor/raw/main/sa_0_4_vit_b_32_linear.pth
```

Use the **ViT-B/32** head with the ViT-B/32 CLIP model from [CLIP.md](CLIP.md). The `l_14` file is for a bigger CLIP model and will
be refused with a message about mismatched sizes.

## 3. Tell the toolkit where it is

```bash
export PHOTOS_TOOLKIT_AESTHETIC_MODEL=~/photos-toolkit-models/aesthetic-head.pth
# Windows PowerShell: $env:PHOTOS_TOOLKIT_AESTHETIC_MODEL = "$HOME\photos-toolkit-models\aesthetic-head.pth"
```

or put the file in the toolkit's models folder named `aesthetic-head.pth` (also `.npz` or `.json`).

The `.pth` file is read by the toolkit itself, **without PyTorch**, with a locked-down reader that accepts only plain number arrays
and refuses anything else (a `.pth` is normally a Python pickle, which could run code, so this matters). If your copy cannot be
read, the error message includes a one-line command that converts it to `.npz` using `uvx --with torch`, run once and not installed.

## 4. Check it with one of your own photos

```bash
uv run photos-toolkit-client aesthetic-check
uv run photos-toolkit-client aesthetic-check --path ~/Pictures/a-photo-you-love.jpg
```

It shows whether both files load and match, and for the photo: **raw score** (the head's own number, about 1 to 10) and the
**ranking score** (0 to 100). Try a photo you love and one you would delete. If the raw numbers all sit in a narrow band far from
4 to 7, tell me: the mapping (4 → 0, 7 → 100) can be adjusted in the calibration step.

## 5. Measure and rank

```bash
uv run photos-toolkit-client rank ~/Pictures/trip                 # the learned score is added automatically once set up
uv run photos-toolkit-client rank ~/Pictures/trip --no-aesthetic  # skip it
uv run photos-toolkit-client best ~/Pictures/trip --goal post_online
```

Photos ranked before only need this one new measurement. Roughly 0.1 to 0.3 seconds per photo on a laptop CPU. Saved scores belong
to the exact pair of files used, so if you change either file, only this score is measured again.

## How it counts

| Goal | learned score |
|---|---|
| `post_online` | 25 (composition drops from 40 to 15) |
| `keep_memories` | 15 (composition drops from 25 to 10) |
| `technical_only` | not used |

A photo without a learned score (files not set up) gives that share back to composition, so results without the files are the same
as before. With 20 or more photos the score is mostly **relative to the rest of the folder**, so a folder of snapshots does not all
look equally bad.

## Honest limits

The score reflects the taste of the people who rated its training photos: it likes saturated, symmetrical, "stock photo"
pictures and can miss story, humour and mood. Treat it as one vote, not a verdict. It does not know who is in a photo.

## Common problems

- `onnxruntime is not installed` → step 1.
- `There is no CLIP model file` → see [CLIP.md](CLIP.md).
- `There is no aesthetic head file` → steps 2 and 3. The message shows the exact path it looked in.
- `expects 768 numbers ... but the CLIP model gives 512` → you downloaded the L/14 head. Use `sa_0_4_vit_b_32_linear.pth`.
- `holds N weight layers` → only the single-layer heads are supported, not the multi-layer ones.
