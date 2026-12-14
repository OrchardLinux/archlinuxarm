#!/usr/bin/env python3
"""Rasterize the release's mark: RGBA pixels on black, SIZE x SIZE.

  boot/generate-logo.py --output FILE [--size N]

FILE gets SIZE*SIZE pixels r, g, b, 255, top row first, anti-aliased and flattened on black
(the screen behind it). Needs rsvg-convert; its PNG is decoded here, so no ImageMagick.
"""
import argparse
import json
from pathlib import Path
import struct
import subprocess
import zlib

HERE = Path(__file__).resolve().parent
MARK = HERE / 'artwork/mark.svg'


def png_rgba(data):
    """(width, height, pixels) of an 8-bit RGBA, non-interlaced PNG (what rsvg-convert writes)."""
    if data[:8] != b'\x89PNG\r\n\x1a\n':
        raise ValueError('Not a PNG')
    position, header, compressed = 8, None, b''
    while position < len(data):
        length, kind = struct.unpack_from('>I4s', data, position)
        body = data[position + 8:position + 8 + length]
        position += 12 + length
        if kind == b'IHDR':
            header = struct.unpack('>IIBBBBB', body)
        elif kind == b'IDAT':
            compressed += body
        elif kind == b'IEND':
            break
    width, height, depth, colour, _, _, interlace = header
    if (depth, colour, interlace) != (8, 6, 0):
        raise ValueError('Expected an 8-bit RGBA, non-interlaced PNG')
    raw, stride = zlib.decompress(compressed), width * 4
    pixels, previous = bytearray(), bytearray(stride)
    for row in range(height):
        start = row * (stride + 1)
        kind, line = raw[start], bytearray(raw[start + 1:start + 1 + stride])
        for i in range(stride):
            left = line[i - 4] if i >= 4 else 0
            up, corner = previous[i], previous[i - 4] if i >= 4 else 0
            if kind == 1:
                line[i] = (line[i] + left) & 0xff
            elif kind == 2:
                line[i] = (line[i] + up) & 0xff
            elif kind == 3:
                line[i] = (line[i] + (left + up) // 2) & 0xff
            elif kind == 4:
                p = left + up - corner
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - corner)
                line[i] = (line[i] + (left if pa <= pb and pa <= pc else up if pb <= pc else corner)) & 0xff
            elif kind != 0:
                raise ValueError('Unknown PNG filter')
        pixels += line
        previous = line
    return width, height, bytes(pixels)


def rgba(size):
    """The mark at SIZE x SIZE, flattened on black: r, g, b, 255 per pixel."""
    png = subprocess.check_output(['rsvg-convert', '-w', str(size), '-h', str(size), str(MARK)])
    width, height, pixels = png_rgba(png)
    if (width, height) != (size, size):
        raise ValueError(f'Unexpected {width}x{height} raster, not {size}x{size}')
    result = bytearray(len(pixels))
    for i in range(0, len(pixels), 4):
        alpha = pixels[i + 3]
        result[i:i + 4] = bytes((pixels[i] * alpha // 255, pixels[i + 1] * alpha // 255,
                                 pixels[i + 2] * alpha // 255, 255))
    return bytes(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--size', type=int, default=json.loads((HERE / 'artwork/presentation.json').read_text())['size'])
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.size <= 0 or args.size > 2048:
        parser.error('Size must be positive, at most 2048')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(rgba(args.size))
    print('Generated', args.size, 'pixel mark:', args.output)


if __name__ == '__main__':
    main()
