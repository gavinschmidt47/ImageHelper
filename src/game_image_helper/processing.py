"""Image processing independently of the desktop interface."""

import math
import os
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps


@dataclass(frozen=True)
class Options:
    straighten: bool = True
    perspective: bool = False
    trim: int = 0
    upright_text: bool = True
    fine_rotation: bool = True


@dataclass
class Result:
    image: Image.Image
    warning: str | None = None


@lru_cache(maxsize=1)
def model_session():
    from rembg import new_session

    if getattr(sys, "frozen", False):
        model_home = Path(sys.executable).parent / "model-data"
        model = model_home / "models" / "u2net" / "u2net.onnx"
        if not model.is_file():
            raise FileNotFoundError(f"Bundled background model is missing: {model}. Keep the app folder together.")
        os.environ.pop("U2NET_HOME", None)
        os.environ["REMBG_HOME"] = str(model_home)
    return new_session("u2net")


def process_image(
    image: Image.Image,
    options: Options,
    selection: tuple[int, int, int, int] | None = None,
    selection_mode: str | None = None,
) -> Result:
    oriented = ImageOps.exif_transpose(image).convert("RGBA")
    if selection_mode not in (None, "rectangle", "restore"):
        raise ValueError("Invalid selection mode.")
    if selection_mode:
        if selection is None:
            raise ValueError("Select an area of the source image first.")
        x1, y1, x2, y2 = selection
        if not (0 <= x1 < x2 <= oriented.width and 0 <= y1 < y2 <= oriented.height):
            raise ValueError("The selection is outside the source image or empty.")
    if selection_mode == "rectangle":
        cutout = oriented.crop(selection)
    else:
        from rembg import remove

        cutout = remove(oriented, session=model_session())
        if not isinstance(cutout, Image.Image):
            raise TypeError("Background removal did not return an image.")
        if selection_mode == "restore" and selection is not None:
            cutout.paste(oriented.crop(selection), selection[:2])
    result = process_cutout(cutout, options)
    if options.upright_text or options.fine_rotation:
        # A disc can lie at any angle, so quarter turns and small skew are not enough.
        if options.upright_text and options.fine_rotation and is_disc(np.array(result.image.getchannel("A"))):
            result.image, warning = orient_disc(result.image)
        else:
            result.image, warning = orient_text(result.image, options.upright_text, options.fine_rotation)
        if warning:
            result.warning = "; ".join(filter(None, (result.warning, warning)))
    return result


@lru_cache(maxsize=1)
def ocr_engine():
    from rapidocr import RapidOCR

    return RapidOCR()


def is_disc(mask: np.ndarray) -> bool:
    """True for a single near-circular subject."""
    binary = np.where(mask > 127, 255, 0).astype(np.uint8)
    contours, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return False
    largest = max(contours, key=cv2.contourArea)
    area = cv2.contourArea(largest)
    # Ignore specks left behind by background removal.
    if sum(cv2.contourArea(contour) for contour in contours) > 1.02 * area:
        return False
    _, radius = cv2.minEnclosingCircle(largest)
    return radius > 0 and area / (math.pi * radius**2) > 0.85


def _on_white(image: Image.Image, limit: int) -> Image.Image:
    background = Image.new("RGB", image.size, "white")
    background.paste(image, mask=image.getchannel("A"))
    background.thumbnail((limit, limit))
    return background


def _recognize(image: Image.Image):
    from rapidocr.utils.output import RapidOCROutput

    result = ocr_engine()(image, use_cls=False)
    if not isinstance(result, RapidOCROutput):
        raise TypeError("Text recognition did not return a recognition result.")
    return result


def _box_angle(box) -> float:
    slope = (box[1] - box[0] + box[2] - box[3]) / 2
    return math.degrees(math.atan2(float(slope[1]), float(slope[0])))


def orient_disc(image: Image.Image) -> tuple[Image.Image, str | None]:
    """Search the full circle for the angle at which the most text reads level."""
    small = _on_white(image, 800)
    best_score, best_angle = 0.0, 0.0
    for coarse in range(0, 360, 30):
        result = _recognize(small.rotate(coarse, expand=True, fillcolor="white"))
        if result.boxes is None or result.txts is None or result.scores is None:
            continue
        lines = []
        for box, text, confidence in zip(result.boxes, result.txts, result.scores):
            weight = max(0, float(confidence) - 0.5) * sum(character.isalnum() for character in text)
            angle = _box_angle(box)
            if weight and abs(angle) <= 20 and np.ptp(box[:, 0]) > 1.5 * np.ptp(box[:, 1]):
                lines.append((angle, weight))
        score = sum(weight for _, weight in lines)
        if score > best_score:
            lines.sort()
            running = 0.0
            for angle, weight in lines:
                running += weight
                if running >= score / 2:
                    best_score, best_angle = score, coarse + angle
                    break
    if not best_score:
        return image, "No readable text found for orientation."
    level = _on_white(image, 1400).rotate(best_angle, expand=True, fillcolor="white")
    skew = text_skew(_recognize(level))
    warning = None if skew is not None else "Disc rotation is approximate; check it and fine-tune."
    return rotate_image(image, best_angle + (skew or 0)), warning


def orient_text(
    image: Image.Image, upright: bool = True, fine_rotation: bool = False
) -> tuple[Image.Image, str | None]:
    """Choose a quarter turn using recognition confidence without auto-flipping text lines."""
    background = _on_white(image, 1400)
    results = []
    scores = []
    for angle in ((0, 90, 180, 270) if upright else (0,)):
        result = _recognize(background.rotate(angle, expand=True))
        texts = result.txts if result.txts is not None else ()
        confidences = result.scores if result.scores is not None else ()
        boxes = result.boxes if result.boxes is not None else ()
        score = sum(
            max(0, float(confidence) - 0.5) * sum(character.isalnum() for character in text)
            for text, confidence, box in zip(texts, confidences, boxes)
            if np.ptp(box[:, 0]) > 1.5 * np.ptp(box[:, 1])
        )
        scores.append(score)
        results.append(result)
    best = int(np.argmax(scores))
    if scores[best] == 0:
        return image, "No readable text found for orientation."
    oriented = image.rotate(best * 90, expand=True)
    if fine_rotation:
        angle = text_skew(results[best])
        if angle is None:
            return oriented, "Fine text rotation could not be estimated; adjust it manually."
        oriented = rotate_image(oriented, angle)
    return oriented, None


def text_skew(result) -> float | None:
    """Estimate skew from consistent, high-confidence horizontal text lines."""
    if result.boxes is None or result.txts is None or result.scores is None:
        return None
    angles = []
    for box, text, confidence in zip(result.boxes, result.txts, result.scores):
        if confidence < 0.75 or sum(character.isalnum() for character in text) < 3:
            continue
        top = box[1] - box[0]
        bottom = box[2] - box[3]
        side = box[3] - box[0]
        width = (np.linalg.norm(top) + np.linalg.norm(bottom)) / 2
        if width < 2 * np.linalg.norm(side):
            continue
        angle = _box_angle(box)
        if abs(angle) <= 15:
            angles.append(angle)
    if len(angles) < 2:
        return None
    median = float(np.median(angles))
    consistent = [angle for angle in angles if abs(angle - median) <= 3]
    if len(consistent) < 2 or len(consistent) * 2 < len(angles):
        return None
    return float(np.median(consistent))


def rotate_image(image: Image.Image, angle: float) -> Image.Image:
    if angle % 360 == 0:
        return image.copy()
    rotated = image.convert("RGBA").rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)
    bounds = rotated.getchannel("A").getbbox()
    return rotated.crop(bounds) if bounds else rotated


def _tight_crop(rgba: np.ndarray, mask: np.ndarray) -> Image.Image:
    points = cv2.findNonZero(mask)
    if points is None:
        raise ValueError("No foreground was detected. Try reducing trim or using another image.")
    x, y, width, height = cv2.boundingRect(points)
    left, top = max(x - 2, 0), max(y - 2, 0)
    right, bottom = min(x + width + 2, rgba.shape[1]), min(y + height + 2, rgba.shape[0])
    return Image.fromarray(rgba[top:bottom, left:right])


def process_cutout(image: Image.Image, options: Options) -> Result:
    if options.trim < 0:
        raise ValueError("Trim cannot be negative.")
    rgba = np.array(image.convert("RGBA"))
    mask = np.where(rgba[:, :, 3] > 127, 255, 0).astype(np.uint8)
    if options.trim:
        size = 2 * options.trim + 1
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
        mask = cv2.erode(mask, kernel, borderType=cv2.BORDER_CONSTANT, borderValue=0)
        rgba[:, :, 3] = np.minimum(rgba[:, :, 3], mask)
    points = cv2.findNonZero(mask)
    if points is None:
        raise ValueError("No foreground was detected. Try reducing trim or using another image.")

    if options.perspective:
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        # Multiple separated items must never be warped as if they were one rectangle.
        if len(contours) == 1:
            contour = contours[0]
            polygon = cv2.approxPolyDP(contour, 0.02 * cv2.arcLength(contour, True), True)
            if len(polygon) == 4 and cv2.isContourConvex(polygon) and cv2.contourArea(polygon) >= 16:
                corners = polygon.reshape(4, 2).astype(np.float32)
                center = corners.mean(axis=0)
                corners = corners[np.argsort(np.arctan2(corners[:, 1] - center[1], corners[:, 0] - center[0]))]
                corners = np.roll(corners, -int(np.argmin(corners.sum(axis=1))), axis=0)
                width = max(np.linalg.norm(corners[1] - corners[0]), np.linalg.norm(corners[2] - corners[3]))
                height = max(np.linalg.norm(corners[3] - corners[0]), np.linalg.norm(corners[2] - corners[1]))
                w, h = math.ceil(width) + 1, math.ceil(height) + 1
                destination = np.array([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], dtype=np.float32)
                matrix = cv2.getPerspectiveTransform(corners, destination)
                transformed = cv2.warpPerspective(rgba, matrix, (w, h), flags=cv2.INTER_LINEAR)
                return Result(Image.fromarray(transformed))
        return Result(_tight_crop(rgba, mask), "Perspective correction was unavailable; used a tight crop.")

    if not options.straighten:
        return Result(_tight_crop(rgba, mask))

    if is_disc(mask):
        return Result(_tight_crop(rgba, mask))

    (cx, cy), (width, height), angle = cv2.minAreaRect(points)
    if width < 1 or height < 1:
        return Result(_tight_crop(rgba, mask), "Foreground was too small to straighten; used a tight crop.")
    while angle > 45:
        angle -= 90
        width, height = height, width
    while angle < -45:
        angle += 90
        width, height = height, width

    # Rotate on a full-size expanded canvas before cropping, avoiding edge clipping.
    matrix = cv2.getRotationMatrix2D((cx, cy), angle, 1)
    image_h, image_w = rgba.shape[:2]
    corners = np.array([[0, 0], [image_w, 0], [image_w, image_h], [0, image_h]], dtype=np.float32)
    rotated_corners = cv2.transform(corners.reshape(1, -1, 2), matrix)[0]
    minimum = np.floor(rotated_corners.min(axis=0))
    maximum = np.ceil(rotated_corners.max(axis=0))
    matrix[:, 2] -= minimum
    canvas_w, canvas_h = (maximum - minimum).astype(int)
    transformed = cv2.warpAffine(rgba, matrix, (canvas_w, canvas_h), flags=cv2.INTER_LINEAR)
    transformed_mask = cv2.warpAffine(mask, matrix, (canvas_w, canvas_h), flags=cv2.INTER_NEAREST)
    return Result(_tight_crop(transformed, transformed_mask))
