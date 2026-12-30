# Game Image Helper

Game Image Helper is a desktop application for preparing photos of game cases,
discs, manuals, and collections. It removes backgrounds, attempts to straighten
and orient subjects, and lets you review, rotate, and crop each result before
saving it as a PNG. Processing runs locally.

For installation, everyday use, and Windows packaging instructions, see
[GUIDE.md](GUIDE.md).

## Backend at a glance

| Component | Role |
| --- | --- |
| [rembg](https://github.com/danielgatis/rembg) | Provides the background-removal API and manages the U-2-Net model session. |
| [U-2-Net](https://github.com/xuebinqin/U-2-Net) | A pretrained salient-object detection model that estimates a foreground mask. |
| [ONNX Runtime](https://onnxruntime.ai/) | Executes the ONNX model locally. The project installs rembg's CPU extra. |
| [OpenCV](https://opencv.org/) and NumPy | Analyze the alpha mask, straighten and crop the foreground, and optionally correct perspective. |
| [RapidOCR](https://github.com/RapidAI/RapidOCR) | Detects and recognizes text to estimate the subject's orientation and text skew. |
| [Pillow](https://python-pillow.org/) | Opens, transforms, previews, and saves images. |
| [PySide6](https://doc.qt.io/qtforpython-6/) | Provides the desktop interface and background worker thread. |

## How rembg and U-2-Net are used

U-2-Net and rembg are different parts of the same background-removal step:
U-2-Net is the neural network; rembg loads it, runs inference, and uses the
predicted foreground mask to make a cutout. The app does not train a model or
send photos to a background-removal service.

The default path in [`processing.py`](src/game_image_helper/processing.py) is:

1. Apply the photo's EXIF orientation and convert it to RGBA.
2. The desktop app asks to load the model at startup, or before processing
   first needs it if loading was deferred. After approval, it creates a rembg
   session with `new_session("u2net")` on a worker thread. The processing
   module also creates the session lazily if called directly. The session is
   cached in memory and reused for subsequent images in the process.
3. Pass the image and session to `rembg.remove(...)`. rembg runs the model
   through ONNX Runtime and returns a Pillow image with the estimated foreground
   and transparency.
4. Pass that cutout to the geometry and optional text-orientation stages below.

The installed rembg implementation resizes an RGB copy to 320 by 320 for
U-2-Net, normalizes its prediction, and resizes the resulting mask to the
original image dimensions. The mask is an estimate, not knowledge of the
object: transparent plastic, reflections, thin edges, and unrelated foreground
objects may be included or lost. Inspect every result.

### Source selections

Two source-view corrections change the background-removal path:

- **Use selection as-is** crops the original, EXIF-oriented photo to the
  selected rectangle and skips rembg. The selected background remains visible.
- **Restore selected area** runs rembg normally, then pastes the original
  pixels from the selected rectangle back into the cutout. This restores both
  foreground and any background within that area.

Both paths still go through the selected geometry and text-orientation options.

### Model origin and storage

The U-2-Net architecture is from Qin et al.'s
[U-2-Net research project](https://github.com/xuebinqin/U-2-Net) and
[paper](https://arxiv.org/abs/2005.09007). The ONNX model used here is the
`u2net` model distributed via
[rembg's GitHub release](https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2net.onnx).
The app uses pretrained weights; it does not create its own.

- **Running from source:** rembg locates or downloads the model on first use.
  With the installed rembg version and default Windows settings, the file is
  `%USERPROFILE%\.rembg\models\u2net\u2net.onnx`. rembg supports environment
  overrides and legacy model locations; see its documentation for details.
  The download requires an internet connection when no usable model is cached.
- **Portable build:** the model must be present at
  `model-data\models\u2net\u2net.onnx` beside `GameImageHelper.exe`. The app
  sets `REMBG_HOME` to that `model-data` folder and clears `U2NET_HOME` for
  the model session. If the file is missing, it reports an error instead of
  downloading it. Keep the entire portable folder together.
- The installed rembg U-2-Net downloader specifies the MD5 checksum
  `60024c5c889badc19c04ad937298a77b` for a download. This does not mean the
  app independently rechecks every existing cached or bundled file.

The portable build also includes RapidOCR model files. With those files and the
U-2-Net model present, the packaged app can process photos offline. Source
setups may need to download model files on first use. Check the upstream
project and model terms before redistributing dependencies or weights.

## Processing pipeline

The processing core is independent of the Qt window and accepts a Pillow image,
an `Options` object, and an optional source selection:

```text
Photo -> EXIF orientation -> rembg / source selection -> alpha-mask geometry
      -> optional text orientation -> preview -> manual edits -> PNG
```

1. **Foreground and trim:** `process_cutout` thresholds the cutout's alpha
   channel to make a binary mask. Optional edge trim erodes that mask and
   removes edge pixels from the alpha channel. An empty foreground raises an
   error.
2. **Geometry:** with perspective enabled, OpenCV attempts a perspective warp
   only for a single convex four-corner contour. Otherwise it falls back to a
   tight crop and returns a warning. Without perspective, straightening uses
   the foreground's minimum-area rectangle, rotates on an expanded canvas, and
   crops to the mask. Near-circular subjects skip this rectangle-based rotation;
   with straightening disabled, the app uses a tight crop.
3. **Text orientation:** RapidOCR analyzes a white-backed, scaled copy of the
   result. For a single near-circular subject, when both upright text and auto
   fine rotation are enabled, the app tests angles around the full circle in
   30-degree steps and uses recognized text to estimate and refine the angle.
   Otherwise it scores quarter turns when upright text is enabled, and
   optionally estimates small skew from consistent text lines. Missing or
   ambiguous text can produce a warning or an incorrect orientation.
4. **Review and save:** the original processed image and per-image rotation
   and crop adjustments remain in memory. Preview and manual save apply those
   adjustments; they do not rerun rembg. The default workflow waits for an
   explicit save, while optional automatic saving writes the initial result.

Multiple objects are processed as one image, not segmented into individually
rotated outputs. Automatic corrections are estimates; use the manual
rotation, crop, and source-selection controls when needed.

## Code layout

- [`run_desktop.py`](run_desktop.py): launches the Qt app and redirects missing
  stdout/stderr to the application log in windowed builds.
- [`src/game_image_helper/processing.py`](src/game_image_helper/processing.py):
  model sessions, image processing, geometry, and OCR orientation.
- [`src/game_image_helper/batch.py`](src/game_image_helper/batch.py):
  per-image result and edit state, edited-image rendering, and PNG output.
- [`src/game_image_helper/desktop.py`](src/game_image_helper/desktop.py):
  preview and controls; its model loader and `BatchWorker` run on worker
  threads. Batch images are processed sequentially and individual errors and
  warnings are reported to the interface.
- [`tests/`](tests/): processing, batch, and review-workflow tests.
- [`pyproject.toml`](pyproject.toml): Python requirements, dependencies, and
  the desktop entry point.

Saved PNGs are written beside the source as `name-processed.png`, with numbered
suffixes when needed. Exclusive file creation prevents overwriting an existing
file. Additions to an existing batch can extend it or start a new one. Unsaved
previews exist only in memory; closing, starting a new batch, or reprocessing
prompts before discarding them.

There is currently no web frontend or API. Keeping the image-processing module
separate from the desktop interface provides a starting point for a future
integration, but does not itself make the Python pipeline browser-compatible.

## Development

Python 3.12 or newer is required. From an activated virtual environment:

```powershell
python -m pip install -e ".[build]"
python run_desktop.py
python -m unittest discover -s tests -v
```

See [GUIDE.md](GUIDE.md) for model setup, user instructions, and the Windows
PyInstaller build procedure. Build separately on each target operating system;
PyInstaller does not cross-compile.
