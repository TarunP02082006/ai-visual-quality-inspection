import io
import os
from pathlib import Path
import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError
from django.conf import settings
from .models import Inspection, Product
from Model.inference import predict

MAX_FILE_SIZE = 5 * 1024 * 1024  # 5 MiB
MIN_DIMENSION = 64
MAX_DIMENSION = 4096
ALLOWED_FORMATS = ('JPEG', 'PNG')

# Silver metal plate framing & colour thresholds
MAX_SATURATION_MEAN = 0.12
MIN_BRIGHTNESS_MEAN = 0.55
MAX_BRIGHTNESS_MEAN = 0.90
BORDER_MEAN_MIN = 45.0
BORDER_MEAN_MAX = 70.0
BORDER_STD_MAX = 15.0
BORDER_STRIP_WIDTH = 12
CENTER_START = 16
CENTER_END = 112  # rows and columns 16 to 111 inclusive
RESIZE_DIM = 128
INVALID_FRAMING_REASON = "Invalid image: not a silver metal plate in the expected framing"

def validate_image_bytes(data: bytes) -> tuple[bool, str | None]:
    """
    Validates image data using Pillow without trusting file extensions or MIME headers.
    Returns (is_valid, failure_reason).
    """
    if len(data) > MAX_FILE_SIZE:
        return False, "File exceeds 5 MiB"

    if len(data) == 0:
        return False, "File is empty"

    is_png_magic = data.startswith(b'\x89PNG\r\n\x1a\n')
    is_jpeg_magic = data.startswith(b'\xff\xd8\xff')
    has_image_magic = is_png_magic or is_jpeg_magic

    try:
        stream = io.BytesIO(data)
        img = Image.open(stream)
        fmt = img.format
        if fmt not in ALLOWED_FORMATS:
            return False, f"Decoded format '{fmt}' is not supported (JPEG or PNG only)"
        img.verify()
    except Exception:
        if has_image_magic:
            return False, "Image is corrupt or truncated"
        return False, "File is not a valid image"

    try:
        stream = io.BytesIO(data)
        img = Image.open(stream)
        img.load()
        w, h = img.size
    except Exception:
        return False, "Image is corrupt or truncated"

    if w < MIN_DIMENSION or h < MIN_DIMENSION:
        return False, f"Image is smaller than {MIN_DIMENSION}x{MIN_DIMENSION} pixels"
    if w > MAX_DIMENSION or h > MAX_DIMENSION:
        return False, f"Image exceeds {MAX_DIMENSION} pixels"

    # Silver metal plate colour, brightness, and framing validation
    try:
        stream.seek(0)
        plate_img = Image.open(stream)
        plate_img = ImageOps.exif_transpose(plate_img).convert("RGB")
        img_128 = plate_img.resize((RESIZE_DIM, RESIZE_DIM))

        # 1. SILVER COLOUR: in the centre region (rows and columns 16 to 111)
        rgb_norm = np.asarray(img_128, dtype=np.float64) / 255.0
        center_rgb = rgb_norm[CENTER_START:CENTER_END, CENTER_START:CENTER_END, :]

        r = center_rgb[:, :, 0]
        g = center_rgb[:, :, 1]
        b = center_rgb[:, :, 2]
        max_rgb = np.maximum(np.maximum(r, g), b)
        min_rgb = np.minimum(np.minimum(r, g), b)
        diff_rgb = max_rgb - min_rgb

        sat = np.zeros_like(max_rgb)
        nz = max_rgb > 0
        sat[nz] = diff_rgb[nz] / max_rgb[nz]
        mean_sat = float(np.mean(sat))

        if mean_sat > MAX_SATURATION_MEAN:
            return False, INVALID_FRAMING_REASON

        # 2. BRIGHTNESS: mean brightness of centre region below 0.55 or above 0.90
        mean_brightness = float(np.mean(center_rgb))
        if mean_brightness < MIN_BRIGHTNESS_MEAN or mean_brightness > MAX_BRIGHTNESS_MEAN:
            return False, INVALID_FRAMING_REASON

        # 3. FRAMING: convert to grayscale 0 to 255. Take 12-pixel strips along all four edges.
        gray_128 = np.asarray(img_128.convert("L"), dtype=np.float64)
        top = gray_128[:BORDER_STRIP_WIDTH, :]
        bottom = gray_128[-BORDER_STRIP_WIDTH:, :]
        left = gray_128[:, :BORDER_STRIP_WIDTH]
        right = gray_128[:, -BORDER_STRIP_WIDTH:]
        border_pixels = np.concatenate([top.ravel(), bottom.ravel(), left.ravel(), right.ravel()])
        border_mean = float(np.mean(border_pixels))
        border_std = float(np.std(border_pixels))

        if not (BORDER_MEAN_MIN <= border_mean <= BORDER_MEAN_MAX and border_std <= BORDER_STD_MAX):
            return False, INVALID_FRAMING_REASON

    except Exception:
        return False, "Image is corrupt or truncated"

    return True, None


def execute_model_inference(image_path: str | Path) -> dict:
    """
    Executes the frozen classifier on the actual saved image path.
    Never modifies the image, threshold, or model weights.
    Returns a dictionary with predicted_class, confidence, defect_probability, model_version.
    """
    return predict(str(image_path))


def process_inspection(inspection: Inspection) -> Inspection:
    """
    Executes validation and inference on an Inspection record.
    If image is invalid, marks status='failed' with failure_reason and no prediction.
    If valid, calls predict() on the saved image and marks status='completed'.
    """
    if inspection.status in ('completed', 'failed'):
        return inspection

    if not inspection.image:
        inspection.status = 'failed'
        inspection.failure_reason = 'No image file uploaded'
        inspection.save()
        return inspection

    inspection.status = 'processing'
    inspection.save(update_fields=['status'])

    image_path = inspection.image.path

    try:
        with open(image_path, 'rb') as f:
            data = f.read()

        is_valid, failure_reason = validate_image_bytes(data)
        if not is_valid:
            inspection.status = 'failed'
            inspection.failure_reason = failure_reason
            inspection.predicted_class = None
            inspection.confidence = None
            inspection.defect_probability = None
            inspection.model_version = None
            inspection.save()
            return inspection

        # Run model inference on saved file path
        result = execute_model_inference(image_path)
        inspection.predicted_class = result['predicted_class']
        inspection.confidence = result['confidence']
        inspection.defect_probability = result['defect_probability']
        inspection.model_version = result['model_version']
        inspection.status = 'completed'
        inspection.failure_reason = None
        inspection.save()
        return inspection

    except Exception as e:
        inspection.status = 'failed'
        inspection.failure_reason = f"Processing error: {str(e)}"
        inspection.save()
        return inspection

