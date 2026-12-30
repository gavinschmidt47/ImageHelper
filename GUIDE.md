# Game Image Helper

Prepare photos of game cases, discs, manuals, and collections as PNG images.
Images are processed locally. Background removal and automatic text orientation
are guesses: review results, especially clear plastic and mixed arrangements.

## Run from source

Use Python 3.12 or newer in a virtual environment:

```powershell
python -m pip install -e ".[build]"
python run_desktop.py
```

The window has photos on the left, the preview in the middle, and controls on
the right grouped as **Process**, **Rotate result**, **Crop result**, **Fix from
source**, and **Save**. The title bar shows the version.

On startup, the app asks whether to load the U-2-Net background-removal model.
You can choose **No** to defer loading; it will ask again when processing
first requires background removal. Loading runs in the background. The
portable app uses its bundled model; a source installation may download it if
it is not cached. The separate OCR model is loaded when text orientation is
used. **Use selection as-is** does not need the background-removal model.

Click **Add photos** to open the Downloads folder, or drop photos into the
window. If photos are already present, choose **Extend current batch** or
**Start new batch**. Starting a new batch asks before discarding unsaved
previews; canceling the file picker leaves the current batch unchanged.
Choose processing settings, and click **Process all** or **Process selected**.
By default, processing produces unsaved previews.
Select each photo in the list to review it. **Show source** and **Show result**
switch views; the one you are already looking at is greyed out. Rotation and
crop controls work only on the result.

- **Rotate result:** use the 90° buttons, drag the **Fine rotation** slider, or
  type an exact angle. **Reset rotation** returns to the automatic result.
- **Crop result:** drag a box on the result and click **Apply crop**. You can
  repeat this to tighten it. **Reset crop** removes all cropping.

Adjustments are retained separately for each photo and do not reprocess it.

Click **Save selected** or **Save all** to save PNGs next to the originals as
`name-processed.png`. Numbers are added when necessary so existing files are
never overwritten. To save immediately after processing, enable **Save
automatically**; later manual adjustments must still be saved. Closing
the app, starting a new batch, or reprocessing an image prompts before
discarding unsaved previews.
Previews are held in memory until saved or the app is closed, so process
smaller batches if memory is limited.

**Auto fine rotation** estimates small corrections from detected text;
**Prioritize upright text** also attempts quarter-turn orientation. Both can be
disabled independently. With both enabled, a single round disc is checked all
the way around the circle, so it can be photographed at any angle. This takes
roughly 5–10 seconds per disc. Discs without readable text, curved text, glare,
and several discs in one photo can still need manual adjustment (several discs
are not rotated individually). The list and completion dialog report failures
and correction warnings.

To preserve clear plastic, select a photo and choose **Show source**. Drag a
rectangle on the photo, then under **Fix from source**:

- **Use selection as-is** keeps all original pixels inside the rectangle,
  including any visible background. It does not remove that background.
- **Restore selected area** runs background removal, then restores the
  original pixels inside the selected rectangle, including any background in
  that area.

Both corrections produce previews (or save immediately when automatic saving is
enabled). Perspective correction is intended for a
single rectangular subject; when the model cannot identify four corners, the
app falls back to a tight crop and flags the result. Edge trim can remove small
details. Review every result: the model may miss transparent case parts or
include unrelated objects, and OCR may pick the wrong text direction.

The portable Windows folder includes the background-removal and OCR models and
works without an internet connection. When running from source, rembg instead
downloads the U2-Net model (about 176 MB) on first use. No photos are sent to
the model host. The windowed Windows build writes diagnostic output to
`%LOCALAPPDATA%\GameImageHelper\Logs\application.log`.

## Windows bundle

Install the build dependencies in a Windows virtual environment, then run:

```powershell
$pythonDlls = python -c "import sys; print(sys.base_prefix + r'\DLLs')"
$env:PATH = "$pythonDlls;$env:PATH"
python -m PyInstaller --noconfirm --windowed --name GameImageHelper --paths src --collect-all rembg --collect-all rapidocr --collect-all pymatting --collect-all onnxruntime run_desktop.py
$modelDir = "dist\GameImageHelper\model-data\models\u2net"
New-Item -ItemType Directory -Force $modelDir | Out-Null
Copy-Item "$env:USERPROFILE\.rembg\models\u2net\u2net.onnx" $modelDir
```

The one-folder build is under `dist\GameImageHelper`; keep its contents
together. Copy the entire folder to another 64-bit Windows computer and open
`GameImageHelper.exe` there; Python is not required. The model-copy step
assumes the default rembg cache; if you use a custom cache, copy your
`u2net.onnx` from that location instead. Build and verify separately on each
operating system. Putting Python's DLL
directory first prevents unrelated OpenSSL libraries on `PATH` from being
bundled in place of Python's.

## Tests

```powershell
python -m unittest discover -s tests -v
```
