"""Only the Linux release build opts into the native strip codec."""
import os
import sys

from setuptools import Extension, setup

extensions = []
if os.environ.get("TAKI_BUILD_STRIPJPEG") == "1":
    if sys.platform != "linux":
        raise RuntimeError("TAKI_BUILD_STRIPJPEG requires a Linux build environment")
    extensions.append(Extension(
        "_taki_stripjpeg", ["native/stripjpeg.c"],
        libraries=["jpeg", "lz4"], extra_compile_args=["-fvisibility=hidden"],
    ))

setup(ext_modules=extensions)
