# CLIP: matching photos by what they show (optional)

The normal search finds photos that are the same picture: resized, re-compressed, slightly cropped. **CLIP** is a
small AI model that describes what a picture *shows*, so it can also group different shots of the same scene.
It is optional, slower, and finds "maybe the same" photos that you have to review.

**The toolkit never downloads the model. You download one file yourself, once.**

## 1. Install the optional package

```bash
cd ~/projects/photos-toolkit
uv sync --extra dev --extra clip        # --extra dev only if you also run the tests
```

## 2. Download the model file

You need the **image** encoder of CLIP ViT-B/32 as an `.onnx` file. A ready-made copy is in the Hugging Face
repository `Xenova/clip-vit-base-patch32` (license: MIT), folder `onnx`:

| File | Size | Notes |
|---|---|---|
| `vision_model_quantized.onnx` | about 89 MB | **Recommended**: small and fast, a little less exact |
| `vision_model.onnx` | about 352 MB | Full precision |

The `fp16`, `q4` and `bnb4` files in that folder are not supported. Download the file in your browser from
`https://huggingface.co/Xenova/clip-vit-base-patch32/tree/main/onnx`, or from a terminal:

```bash
mkdir -p ~/photos-toolkit-models
curl -L -o ~/photos-toolkit-models/clip-image.onnx \
  https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/main/onnx/vision_model_quantized.onnx
```

## 3. Tell the toolkit where it is

Either set the variable (add it to your shell profile to keep it):

```bash
export PHOTOS_TOOLKIT_CLIP_MODEL=~/photos-toolkit-models/clip-image.onnx
# Windows PowerShell: $env:PHOTOS_TOOLKIT_CLIP_MODEL = "$HOME\photos-toolkit-models\clip-image.onnx"
```

or copy the file, named `clip-image.onnx`, into the toolkit's models folder (`uv run photos-toolkit-client setup`
shows where the data folder is; the models folder is `cache/models` inside the cache folder).

## 4. Check it

```bash
uv run photos-toolkit-client clip-check
```

Expected: `CLIP is ready.`, the picture size (224x224) and the numbers per photo (512 for ViT-B/32). If not, the
`Problem:` line says what to do. Common ones: onnxruntime not installed (step 1), no file at the path (steps 2-3),
a damaged or partly downloaded file (download again), or the text model instead of the image model.

Use the same model file for everything: embeddings are tied to the exact file, and a different file means they are
made again.
