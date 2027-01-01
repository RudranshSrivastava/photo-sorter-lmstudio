"""Prepare small in-memory images for the inventory and optional thumbnails."""

import io

from PIL import Image, ImageOps

try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
except ImportError:
    pass


def square(image, size=256):
    image = image.convert("RGB")
    edge = min(image.size)
    left, top = (image.width - edge) // 2, (image.height - edge) // 2
    return image.crop((left, top, left + edge, top + edge)).resize((size, size))


def photo_pixels(path):
    with Image.open(path) as original:
        dimensions = original.size
        original.draft("RGB", (512, 512))
        with io.BytesIO() as buffer:
            square(ImageOps.exif_transpose(original)).save(buffer, format="JPEG", quality=80)
            buffer.seek(0)
            with Image.open(buffer) as preview:
                return dimensions, preview.copy()
