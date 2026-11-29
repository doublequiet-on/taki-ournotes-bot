"""Downsample the delivered three-times PNG to the chat preview width."""
import sys

from PIL import Image


if __name__ == "__main__":
    source, target = sys.argv[1:]
    with Image.open(source) as image:
        height = round(390 * image.height / image.width)
        image.resize((390, height), Image.Resampling.LANCZOS).save(target)
