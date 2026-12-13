"""Limits for locally rendered query results, independent of incoming attachments."""

MAX_IMAGE_BYTES = 10_000_000
MAX_IMAGE_EDGE = 49_152
MAX_IMAGE_PIXELS = 128_000_000
PRIVATE_IMAGE_BYTES = 4_000_000
GROUP_IMAGE_BOX = (240, 320)


def display_size(width: int, height: int) -> tuple[int, int]:
    scale = min(1, GROUP_IMAGE_BOX[0] / width, GROUP_IMAGE_BOX[1] / height)
    return max(1, int(width * scale + .5)), max(1, int(height * scale + .5))
