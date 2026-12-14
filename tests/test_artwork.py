"""The boot artwork: the mark, the PNG reader, the splash and logo formats."""
import importlib.util
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

PROJECT = Path(__file__).resolve().parents[1]
BOOT = PROJECT / 'boot'


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace('-', '_'), BOOT / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


logo, splash = load('generate-logo'), load('splash')


def png(width, rows):
    """An 8-bit RGBA PNG of ROWS: [(filter, raw row bytes)]."""
    def chunk(kind, body):
        return struct.pack('>I', len(body)) + kind + body + struct.pack('>I', zlib.crc32(kind + body))
    data = b''.join(bytes([kind]) + row for kind, row in rows)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, len(rows), 8, 6, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(data)) + chunk(b'IEND', b''))


class Artwork(unittest.TestCase):
    def test_the_mark_is_this_repositorys_own(self):
        # The Arch Linux logo is a trademark this unofficial release has no permission for.
        source = json.loads((BOOT / 'artwork/source.json').read_text())
        self.assertEqual(source['file'], 'mark.svg')
        self.assertIn('trademark', source['why'])
        mark = (BOOT / 'artwork/mark.svg').read_text()
        self.assertIn('<svg', mark)
        self.assertNotIn('<image', mark)    # drawn here, nothing embedded
        self.assertEqual(logo.MARK, BOOT / 'artwork/mark.svg')

    def test_the_png_reader_undoes_every_filter(self):
        first = bytes([10, 20, 30, 255, 40, 50, 60, 128])
        rows = [(0, first), (1, bytes([10, 20, 30, 255, 30, 30, 30, 129])),   # sub
                (2, bytes(8)), (3, bytes([5, 10, 15, 128, 0, 0, 0, 0])),       # up, average
                (4, bytes([0, 0, 0, 0, 0, 0, 0, 0]))]                            # paeth
        width, height, pixels = logo.png_rgba(png(2, rows))
        self.assertEqual((width, height), (2, 5))
        self.assertEqual(pixels[:8], first)
        self.assertEqual(pixels[8:16], bytes([10, 20, 30, 255, 40, 50, 60, 128]))
        self.assertEqual(pixels[16:24], pixels[8:16])
        self.assertEqual(pixels[24:28], bytes([10, 20, 30, 255]))

    def test_the_splash_is_orchards_ospl_in_xrgb(self):
        data = splash.splash(bytes([0xa8, 0x00, 0x30, 255]) * 4)
        self.assertEqual(data[:12], b'OSPL' + struct.pack('<II', 2, 2))
        self.assertEqual(data[12:16], bytes([0x30, 0x00, 0xa8, 0]))
        self.assertEqual(len(data), 12 + 4 * 4)

    @unittest.skipUnless(shutil.which('rsvg-convert'), 'needs rsvg-convert')
    def test_the_artwork_builds_a_splash_and_logo_of_their_formats(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'artwork'
            subprocess.run([sys.executable, str(BOOT / 'build-artwork.py'), '--output', str(output)], check=True)
            size = json.loads((BOOT / 'artwork/presentation.json').read_text())['size']
            data = (output / 'splash').read_bytes()
            self.assertEqual(data[:12], b'OSPL' + struct.pack('<II', size, size))
            self.assertEqual(len(data), 12 + size * size * 4)
            # The mark's grey (#C9CED6, as b, g, r, 0) in the middle, black around it.
            pixels = {data[i:i + 4] for i in range(12, len(data), 4)}
            self.assertIn(bytes([0xd6, 0xce, 0xc9, 0]), pixels)
            self.assertEqual(data[12:16], bytes(4))
            image = (output / 'logo.bin').read_bytes()
            self.assertTrue(image.startswith(b'm1n1_logo_256128'))
            self.assertEqual(len(image), 16 + (256 * 256 + 128 * 128) * 4)


if __name__ == '__main__':
    unittest.main()
