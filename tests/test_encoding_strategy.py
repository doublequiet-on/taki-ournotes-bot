"""Explicit same-canvas codec experiment and byte-only upload contract."""
import asyncio
import base64
import io
import json
import os
import random
import struct
import time
import unittest
import zlib
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from PIL import Image
from ournotes_bot.rendering import image_output as enc
from ournotes_bot.rendering import html_sheet, strip_sheet
from ournotes_bot.platforms.qq.qq import _upload_image

class EncodingStrategyTests(unittest.TestCase):
    def test_large_sheet_stops_only_a_losing_profile_and_keeps_exact_fit(self):
        completed = []

        def write(image, stream, *, quality, **options):
            stream.write(b"jpeg")
            if quality == 95:
                stream.write(b"!")
            completed.append(quality)

        with Image.new("RGB", (12, 8)) as image, patch.object(enc, "_LARGE_CANVAS", 1), \
             patch.object(enc, "MAX_IMAGE_BYTES", 4), patch.object(Image.Image, "save", write):
            self.assertEqual(enc.encode_image(image, strategy="sheet"), b"jpeg")
            self.assertEqual(completed, [92])
            completed.clear()
            measured = enc.encode_image_result(image, strategy="sheet")
            self.assertEqual(completed, [95, 92])
            self.assertEqual([a.bytes for a in measured.attempts], [5, 4])
            self.assertEqual(measured.data, b"jpeg")

    def test_large_sheet_last_profile_preserves_scaling_and_real_jpeg_bytes(self):
        raw = random.Random(55).randbytes(256 * 256 * 3)
        with Image.frombytes("RGB", (256, 256), raw) as image, patch.object(enc, "_LARGE_CANVAS", 1), \
             patch.object(enc, "MAX_IMAGE_BYTES", 20_000):
            measured = enc.encode_image_result(image, strategy="sheet")
            self.assertLess(measured.size[0], image.width)
            self.assertEqual(enc.encode_image(image, strategy="sheet"), measured.data)
            with patch.object(Image.Image, "save", side_effect=OSError("encoder failed")):
                with self.assertRaisesRegex(OSError, "encoder failed"):
                    enc.encode_image(image, strategy="sheet")

    def test_png_is_lossless_and_default_stays_jpeg(self):
        with Image.new('RGBA',(80,90),(15,34,89,170)) as source:
            default=enc.encode_image(source,preserve_size=True)
            result=enc.encode_image_result(source,preserve_size=True,strategy='png-first')
            self.assertTrue(default.startswith(b'\xff\xd8'))
            self.assertTrue(result.data.startswith(b'\x89PNG\r\n\x1a\n'))
            self.assertEqual((result.format,result.mime,result.size,len(result.attempts)),('PNG','image/png',(80,90),1))
            with Image.open(io.BytesIO(result.data)) as decoded:
                self.assertEqual(decoded.mode,source.mode)
                self.assertEqual(decoded.tobytes(),source.tobytes())

    def test_png_over_budget_uses_original_jpeg_sequence_and_canvas(self):
        with Image.frombytes('RGB',(128,128),random.Random(2).randbytes(128*128*3)) as source:
            legacy=enc.encode_image(source,preserve_size=True)
            with patch.object(enc,'MAX_IMAGE_BYTES',len(legacy)):
                result=enc.encode_image_result(source,preserve_size=True,strategy='png-first')
            self.assertEqual(result.data,legacy)
            self.assertEqual([x.format for x in result.attempts],['PNG','JPEG'])
            self.assertEqual(result.attempts[0].failure,'byte_budget')
            self.assertEqual(result.size,source.size)

    def test_all_candidates_fail_without_resize_and_owned_canvas_closes(self):
        source=Image.new('RGB',(80,90))
        with patch.object(enc,'MAX_IMAGE_BYTES',1), patch.object(Image.Image,'resize',side_effect=AssertionError('resize')):
            with self.assertRaises(enc.ImageBudgetError) as caught:
                enc.encode_image_result(source,close_input=True,preserve_size=True,strategy='png-first',quality_steps=(95,90,72))
        attempts=caught.exception.encoding_attempts
        self.assertEqual([a.format for a in attempts],['PNG','JPEG','JPEG','JPEG'])
        self.assertTrue(all(a.failure=='byte_budget' for a in attempts))
        with self.assertRaises(ValueError):source.getpixel((0,0))

    def test_geometry_fails_before_conversion_or_encoding(self):
        with Image.new('RGBA',(80,90)) as source, patch.object(Image,'new',side_effect=AssertionError('allocation')), patch.object(Image.Image,'save',side_effect=AssertionError('encoding')):
            with self.assertRaises(enc.ImageBudgetError) as caught:
                enc.encode_image_result(source,preserve_size=True,strategy='png-first',max_pixels=100)
        self.assertEqual(caught.exception.encoding_attempts,())

    def test_optimized_jpeg_error_retains_original_retry(self):
        save=Image.Image.save
        def fail(image,out,**kwargs):
            if kwargs.get('optimize'):raise OSError('libjpeg')
            return save(image,out,**kwargs)
        with Image.new('RGB',(80,90)) as source, patch.object(Image.Image,'save',fail):
            result=enc.encode_image_result(source,preserve_size=True)
        self.assertEqual(result.attempts[0].failure,'OSError')
        self.assertEqual(dict(result.attempts[1].parameters)['optimize'],False)
        self.assertTrue(result.data.startswith(b'\xff\xd8'))

    def test_png_failure_is_reported_not_silently_hidden(self):
        with Image.new('RGB',(80,90)) as source, patch.object(Image.Image,'save',side_effect=OSError('encoder')):
            with self.assertRaises(OSError) as caught:
                enc.encode_image_result(source,preserve_size=True,strategy='png-first')
        self.assertEqual(caught.exception.encoding_attempts[0].failure,'OSError')

    def test_no_implicit_resize_strategy(self):
        with Image.new('RGB',(80,90)) as source:
            with self.assertRaises(ValueError):enc.encode_image(source,strategy='png-first')


    def test_png_upload_keeps_raw_bytes_and_existing_request_fields(self):
        with Image.new('RGB',(80,90)) as source:
            payload=enc.encode_image(source,preserve_size=True,strategy='png-first')
        async def run():
            for group in (True,False):
                request=AsyncMock(return_value={'file_info':'offline'})
                await _upload_image(SimpleNamespace(_http=SimpleNamespace(request=request)),'fixture',payload,group)
                body=request.call_args.kwargs['json']
                self.assertEqual(set(body),{'file_type','file_data','srv_send_msg'})
                self.assertEqual(base64.b64decode(body['file_data']),payload)
        asyncio.run(run())

    def test_gallery_explicit_strategy_exports_correct_extension(self):
        import subprocess, sys, tempfile, json
        from pathlib import Path
        root=Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as folder:
            subprocess.run([sys.executable,'-B',str(root/'scripts/export_output_gallery.py'),
                '--only','song-list-17-page1','--encoding-strategy','png-first','--output',folder],check=True,capture_output=True)
            item=json.loads((Path(folder)/'manifest.json').read_bytes())['samples'][0]['files'][0]
            self.assertTrue(item['image_file'].endswith('.png'))
            self.assertEqual(item['mime'],'image/png')
            self.assertTrue((Path(folder)/item['image_file']).read_bytes().startswith(b'\x89PNG'))


class StripSheetTests(unittest.TestCase):
    """Use small budgets to exercise the real browser protocol and JPEG decisions."""

    @staticmethod
    def source():
        pixels = random.Random(243).randbytes(61 * 251 * 3)
        with Image.frombytes("RGB", (61, 251), pixels) as image:
            return image.resize((257, 1087), Image.Resampling.NEAREST)

    @staticmethod
    def frames(image, tw=133, th=177, *, alpha=False):
        head = dict(protocol=1, ok=True, width=image.width, height=image.height,
                    tileWidth=tw, tileHeight=th)
        parts = [json.dumps(head).encode()]
        for y in range(0, image.height, th):
            for x in range(0, image.width, tw):
                box = x, y, min(x + tw, image.width), min(y + th, image.height)
                with image.crop(box) as tile, io.BytesIO() as out:
                    if alpha:
                        tile.putalpha(42)
                    tile.save(out, "PNG")
                    parts.append(out.getvalue())
        return parts

    @staticmethod
    def capture(parts, *, enabled=True, limit=1_000_000, private=False):
        wire = io.BytesIO(b"".join(struct.pack(">I", len(p)) + p for p in parts))
        stream = SimpleNamespace(recv_into=wire.readinto, settimeout=lambda _: None)
        with patch.dict(os.environ, OURNOTES_HTML_STRIPS="1" if enabled else "0"), \
             patch.object(strip_sheet, "JPEG_ONLY_PIXELS", 1), patch.object(enc, "_LARGE_CANVAS", 1), \
             patch.object(enc, "MAX_IMAGE_BYTES", limit), patch.object(enc, "PRIVATE_IMAGE_BYTES", limit):
            return html_sheet._combine(stream, time.monotonic() + 20, private)

    def test_default_disabled_missing_codec_and_excess_row_width_stay_on_pillow(self):
        self.assertGreaterEqual(strip_sheet.JPEG_ONLY_PIXELS, enc._LARGE_CANVAS)
        with patch.dict(os.environ, OURNOTES_HTML_STRIPS="0"), \
             patch.object(strip_sheet, "JPEG_ONLY_PIXELS", 100), \
             patch.object(strip_sheet, "_codec", return_value=None) as load:
            with strip_sheet.new_sheet(11, 10, 10) as full:
                self.assertIsInstance(full, Image.Image)
            os.environ["OURNOTES_HTML_STRIPS"] = "1"
            with strip_sheet.new_sheet(9, 10, 10) as short:
                self.assertIsInstance(short, Image.Image)
            with patch.object(strip_sheet, "_MAX_ROW_PIXELS", 99), strip_sheet.new_sheet(11, 10, 10) as wide:
                self.assertIsInstance(wide, Image.Image)
            load.assert_not_called()
            with strip_sheet.new_sheet(11, 10, 10) as missing:
                self.assertIsInstance(missing, Image.Image)
            load.assert_called_once_with()

    def test_mid_row_cache_limit_and_codec_error_do_not_lose_rows(self):
        with self.source() as image:
            parts = self.frames(image, alpha=True)
        expected = self.capture(parts, enabled=False)
        # A size-limited cache can fill after the socket has delivered several rows.
        codec = SimpleNamespace(MAX_BLOCK_PIXELS=15_000, MAX_BLOCKS=1024,
                                pack=lambda rgb: rgb, unpack=lambda data, n: data,
                                jpeg=Mock(side_effect=OSError("encoder")))
        with patch.object(strip_sheet, "_codec", return_value=codec), \
             patch.object(strip_sheet, "_MAX_PACKED", 190_000):
            self.assertEqual(self.capture(parts), expected)
            codec.jpeg.assert_not_called()
            with patch.object(codec, "pack", side_effect=OSError("packing")), \
                 self.assertLogs(strip_sheet.logger, level="WARNING"):
                self.assertEqual(self.capture(parts), expected)

    def test_bad_late_tile_never_returns_a_partial_sheet(self):
        with self.source() as image:
            parts = self.frames(image)
        codec = SimpleNamespace(MAX_BLOCK_PIXELS=1_000_000, MAX_BLOCKS=1024,
                                pack=lambda _: b"block", jpeg=Mock())
        with patch.object(strip_sheet, "_codec", return_value=codec):
            with self.assertRaisesRegex(html_sheet.HtmlRenderError, "Incomplete browser response"):
                self.capture(parts[:-1])
            with self.assertRaisesRegex(html_sheet.HtmlRenderError, "Incomplete image tile"):
                self.capture(parts[:-1] + parts[1:2])
            with self.assertRaises(OSError):
                self.capture(parts[:-1] + [parts[-1][:len(parts[-1]) // 2]])
            codec.jpeg.assert_not_called()

    def native(self):
        try:
            import _taki_stripjpeg
        except ImportError:
            if os.environ.get("TAKI_BUILD_STRIPJPEG") == "1":
                raise
            self.skipTest("Optional Linux strip codec is not installed")
        self.assertIs(strip_sheet._codec(), _taki_stripjpeg)
        return _taki_stripjpeg

    def test_runtime_codec_mismatch_disables_strips_before_receiving_large_rows(self):
        codec = SimpleNamespace(MAX_OUTPUT=10_000_000, pack=bytes, jpeg=Mock(return_value=b"other"))
        with patch.dict("sys.modules", {"_taki_stripjpeg": codec}), \
             self.assertLogs(strip_sheet.logger, level="WARNING") as log:
            strip_sheet._codec.cache_clear()
            self.addCleanup(strip_sheet._codec.cache_clear)
            self.assertIsNone(strip_sheet._codec())
            self.assertIsNone(strip_sheet._codec())
        self.assertIn("differs from Pillow", log.output[0])
        codec.jpeg.assert_called_once()

    def test_diagnostics_keep_complete_attempt_sizes_including_private_retries(self):
        codec = self.native()
        with self.source() as image, patch.object(enc, "_LARGE_CANVAS", 1), \
             patch.object(strip_sheet, "JPEG_ONLY_PIXELS", 1), \
             patch.object(enc, "MAX_IMAGE_BYTES", 29_000), patch.object(enc, "PRIVATE_IMAGE_BYTES", 29_000):
            for strategy in ("sheet", "sheet-private"):
                with self.subTest(strategy=strategy):
                    expected = enc.encode_image_result(image, strategy=strategy)
                    storage = strip_sheet.StripSheet(*image.size, codec)
                    storage.add(image, 0, 0)
                    actual = enc.encode_image_result(storage, strategy=strategy, close_input=True)
                    self.assertEqual(actual.attempts, expected.attempts)
                    self.assertEqual(actual.data, expected.data)

    def test_native_all_profiles_exact_fit_and_full_overflow_count(self):
        codec = self.native()
        with self.source() as image:
            blocks = []
            for y in range(0, image.height, 139):
                with image.crop((0, y, image.width, min(y + 139, image.height))) as band:
                    raw = band.tobytes()
                    blocks.append((band.height, codec.pack(raw)))
                    self.assertEqual(codec.unpack(blocks[-1][1], len(raw)), raw)
            for sub, qualities in [(0, (95, 92, 90, 88)), (2, (92, 90, 88, 86, 84, 80, 78, 76, 72))]:
                for quality in qualities:
                    with self.subTest(q=quality, sub=sub), io.BytesIO() as out:
                        image.save(out, "JPEG", quality=quality, subsampling=sub, optimize=False)
                        expected = out.getvalue()
                        args = (tuple(blocks), *image.size, quality, sub)
                        self.assertEqual(codec.jpeg(*args, len(expected), False), expected)
                        self.assertIsNone(codec.jpeg(*args, len(expected) - 1, False))
                        self.assertEqual(codec.jpeg(*args, 173, True), len(expected))
        with self.assertRaises(ValueError):
            codec.jpeg(((1, b"x"),), 9, 2, 95, 0, 500, False)
        with self.assertRaises(OSError):
            codec.jpeg(((2, b"x"),), 9, 2, 95, 0, 500, False)

    def test_group_private_and_resizing_preserve_the_complete_jpeg(self):
        codec = self.native()
        with self.source() as image:
            frames = self.frames(image)
        for private in (False, True):
            for limit in (1_000_000, 74_000, 29_000):
                with self.subTest(limit=limit, private=private):
                    expected = self.capture(frames, enabled=False, private=private, limit=limit)
                    with patch.object(codec, "jpeg", wraps=codec.jpeg) as save:
                        result = self.capture(frames, private=private, limit=limit)
                        self.assertEqual(result, expected)
                        self.assertEqual(save.call_args_list[0].args[3], 72 if private else 95)
                    if limit == 29_000:
                        with Image.open(io.BytesIO(result)) as resized:
                            self.assertLess(resized.width, 257)

    def test_failed_native_profile_retries_on_the_original_canvas(self):
        codec = self.native()
        with self.source() as image:
            parts = self.frames(image, tw=image.width)
        expected = self.capture(parts, enabled=False)
        with patch.object(codec, "jpeg", side_effect=OSError("profile")), \
             self.assertLogs(enc.logger, level="WARNING"):
            self.assertEqual(self.capture(parts), expected)
        with patch.object(codec, "jpeg", side_effect=MemoryError), \
             patch.object(strip_sheet.StripSheet, "materialize") as restore:
            with self.assertRaises(MemoryError):
                self.capture(parts)
            restore.assert_not_called()

    def test_wide_downscale_keeps_filter_coordinates_and_does_not_restore_full_width(self):
        codec = SimpleNamespace(MAX_BLOCK_PIXELS=36_000, MAX_BLOCKS=1024,
                                pack=zlib.compress, unpack=lambda data, n: zlib.decompress(data))
        with self.source() as image:
            storage = strip_sheet.StripSheet(*image.size, codec)
            self.assertIs(storage.add(image, 0, 0), storage)
            with self.assertRaisesRegex(ValueError, "owned HTML sheets"):
                enc.encode_image(storage, strategy="sheet")
            self.assertTrue(storage.blocks)
            shape = (183, 773)
            with patch.object(enc, "_LARGE_CANVAS", 1), patch.object(strip_sheet, "_MAX_ROW_PIXELS", 40_000):
                with enc._scale_copy(image, shape) as expected, patch.object(Image, "new", wraps=Image.new) as allocate:
                    with enc._scale_copy(storage, shape) as result:
                        self.assertEqual(result.tobytes(), expected.tobytes())
                    # frombytes must allocate each decoded source block at its
                    # native width. No wider vertical window may be assembled.
                    for call in allocate.call_args_list:
                        width, height = call.args[1]
                        if width == image.width:
                            self.assertLessEqual(width * height, codec.MAX_BLOCK_PIXELS)
            self.assertFalse(storage.blocks)
            self.assertEqual(storage.used, 0)
            storage.close()

    def test_resizing_shares_the_block_budget_and_preserves_rows_on_fallback(self):
        codec = SimpleNamespace(MAX_BLOCK_PIXELS=36_000, MAX_BLOCKS=1024,
                                pack=zlib.compress, unpack=lambda data, n: zlib.decompress(data))
        shape = (183, 773)
        with self.source() as image, patch.object(enc, "_LARGE_CANVAS", 1), \
             patch.object(strip_sheet, "JPEG_ONLY_PIXELS", 1), enc._scale_copy(image, shape) as expected:
            storage = strip_sheet.StripSheet(*image.size, codec)
            storage.add(image, 0, 0)
            # The encoded first band fits on its own, but not alongside the
            # remaining source rows. The rest of the output must still follow.
            with expected.crop((0, 0, shape[0], 512)) as first:
                probe = strip_sheet.StripSheet(*shape, codec)
                probe.add(first, 0, 0)
                cap = probe.used
                probe.close()
            self.assertLess(storage.used, cap)
            with patch.object(strip_sheet, "_MAX_PACKED", cap), \
                 patch.object(strip_sheet.StripSheet, "materialize", autospec=True,
                              side_effect=strip_sheet.StripSheet.materialize) as restore:
                with enc._scale_copy(storage, shape) as result:
                    self.assertEqual(result.tobytes(), expected.tobytes())
                self.assertEqual(restore.call_args.args[1], 0)
            self.assertFalse(storage.blocks)
            self.assertEqual(storage.used, 0)
