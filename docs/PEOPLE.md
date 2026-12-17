# People: closed eyes, smiles and cut-off faces (optional)

Ranking can also judge **the people in a photo**: are their eyes open, are they smiling, is a face cut off by the edge of the
picture. This uses a small AI model that runs on your computer. It is optional: without it everything else in ranking works
the same, and photos are simply not judged on people.

**The toolkit never downloads the model. You download one file yourself, once.**

## 1. Install the optional package

```bash
cd ~/projects/photos-toolkit
uv sync --extra dev --extra people        # --extra dev only if you also run the tests
```

This installs Google's `mediapipe` package (a few tens of MB). It runs locally and sends nothing anywhere.

## 2. Download the model file

You need MediaPipe's **Face Landmarker** model, `face_landmarker.task` (about 4 MB, Apache-2.0 license). Google publishes it on
the MediaPipe Face Landmarker page (search for "MediaPipe Face Landmarker" and use the model link, the `float16` one). From a
terminal:

```bash
mkdir -p ~/photos-toolkit-models
curl -L -o ~/photos-toolkit-models/face_landmarker.task \
  https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/latest/face_landmarker.task
```

## 3. Tell the toolkit where it is

Either set the variable (add it to your shell profile to keep it):

```bash
export PHOTOS_TOOLKIT_FACE_MODEL=~/photos-toolkit-models/face_landmarker.task
```

or put the file in the toolkit's models folder under the name `face_landmarker.task`. Run `photos-toolkit-client people-check`
to see which folder that is.

## 4. Check it with one of your own photos

```bash
uv run photos-toolkit-client people-check
uv run photos-toolkit-client people-check --path ~/Pictures/family-photo.jpg
```

The second command prints, for every face it finds, how big it is, and the numbers the model sees: **blink** (0 = eyes open,
1 = closed), **smile** (0 = none, 1 = broad) and **jaw open**. Try a photo where someone blinked: its blink number should be high.
If the numbers look wrong for your photos, tell me, and the thresholds can be tuned in the calibration step.

## 5. Measure and rank

```bash
uv run photos-toolkit-client rank ~/Pictures/trip            # people are measured automatically once the model is set up
uv run photos-toolkit-client rank ~/Pictures/trip --no-people   # skip people
uv run photos-toolkit-client best ~/Pictures/trip --goal keep_memories
```

Photos you ranked earlier only need the new people measurement: sharpness, composition and the rest are not measured again.

## How people are scored

For every **main face** (at least 1% of the picture and at least a quarter the size of the biggest face; bystanders far away are
ignored):

| Part | Counts | What it looks at |
|---|---|---|
| eyes | 50% | open eyes score 100, closed eyes 0 |
| smile | 25% | a neutral face is fine (55); a smile scores up to 100; a wide-open mouth (mid-word) loses a little |
| framing | 25% | 0 when the face touches or crosses the edge of the picture |

A photo's people score is half the **average** and half the **worst** face, so in a group shot one person with closed eyes shows.
Photos with no people are not punished: for them the people share is left out and the other shares are spread over what is measured.

People count 20% for the **post online** goal and 40% for **keep memories** (change it with `--weights`, for example
`--weights technical=40,composition=20,people=40`). Videos are not judged on people yet.

## Common problems

- `The mediapipe package is not installed` → step 1.
- `There is no face model file at ...` → step 2 and 3. The message shows the exact path it looked in.
- `The model file ... could not be loaded` → the file is damaged or is not the `face_landmarker.task` file. Download it again.
- Everyone looks like they blink → the person is looking down or the face is turned away; the model reads that as closing the eyes.
