"""Batch processing and collision-safe PNG output."""

from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from game_image_helper.processing import Options, process_image, rotate_image


@dataclass
class BatchResult:
    source: Path
    output: Path | None = None
    warning: str | None = None
    error: str | None = None
    image: Image.Image | None = None
    angle: float = 0
    dirty: bool = False
    # (left, top, right, bottom) in pixels from the center of the rotated image.
    crop: tuple[float, float, float, float] | None = None


def _crop_box(image: Image.Image, crop: tuple[float, float, float, float]) -> tuple[int, int, int, int]:
    center_x, center_y = image.width / 2, image.height / 2
    left = max(0, round(center_x + crop[0]))
    top = max(0, round(center_y + crop[1]))
    right = min(image.width, round(center_x + crop[2]))
    bottom = min(image.height, round(center_y + crop[3]))
    if left >= right or top >= bottom:
        return 0, 0, image.width, image.height
    return left, top, right, bottom


def edited_image(outcome: BatchResult) -> Image.Image:
    """Apply the rotation and crop adjustments to a processed result."""
    if outcome.image is None:
        raise ValueError("There is no processed image to edit.")
    image = rotate_image(outcome.image, outcome.angle)
    return image.crop(_crop_box(image, outcome.crop)) if outcome.crop else image


def add_crop(outcome: BatchResult, selection: tuple[int, int, int, int]) -> None:
    """Crop to a selection made on the current edited image."""
    if outcome.image is None:
        raise ValueError("There is no processed image to crop.")
    image = rotate_image(outcome.image, outcome.angle)
    left, top, _, _ = _crop_box(image, outcome.crop) if outcome.crop else (0, 0, 0, 0)
    x = left - image.width / 2
    y = top - image.height / 2
    outcome.crop = (x + selection[0], y + selection[1], x + selection[2], y + selection[3])


def save_new_png(image: Image.Image, source: Path) -> Path:
    for number in range(100000):
        suffix = "" if number == 0 else f"-{number}"
        path = source.with_name(f"{source.stem}-processed{suffix}.png")
        try:
            file = path.open("xb")
        except FileExistsError:
            continue
        try:
            with file:
                image.save(file, format="PNG")
        except Exception:
            path.unlink(missing_ok=True)
            raise
        return path
    raise OSError("Could not find an available output filename.")


def process_file(path: Path, options: Options) -> BatchResult:
    try:
        with Image.open(path) as image:
            result = process_image(image, options)
        output = save_new_png(result.image, path)
        return BatchResult(path, output, result.warning)
    except Exception as error:
        return BatchResult(path, error=f"{type(error).__name__}: {error}")
