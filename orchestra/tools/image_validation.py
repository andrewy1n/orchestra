"""Validate in-memory images by decoding every frame."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from io import BytesIO

# simplejpeg ships extension stubs without a py.typed marker.
import simplejpeg  # pyright: ignore[reportMissingTypeStubs]
from PIL import Image


def validate_image(data: bytes, format_name: str) -> None:
    if format_name == "JPEG":
        if not data.endswith(b"\xff\xd9"):
            raise ValueError("missing JPEG end marker")
        height, width, colorspace, _ = simplejpeg.decode_jpeg_header(data, strict=True)
        limit = Image.MAX_IMAGE_PIXELS
        if limit is not None and height * width > 2 * limit:
            raise ValueError("JPEG dimensions exceed the decoder limit")
        output = "CMYK" if colorspace.upper() in {"CMYK", "YCCK"} else "RGB"
        decode: Callable[..., object] = vars(simplejpeg)["decode_jpeg"]
        decode(data, colorspace=output, strict=True)
        return
    if int.from_bytes(data[4:8], "little") + 8 != len(data):
        raise ValueError("incomplete WebP container")
    try:
        with closing(Image.open(BytesIO(data), formats=(format_name,))) as image:
            for frame in range(getattr(image, "n_frames", 1)):
                image.seek(frame)
                image.load()
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise ValueError(str(exc)) from exc
