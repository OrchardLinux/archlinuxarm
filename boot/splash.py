#!/usr/bin/env python3
"""orchard's boot splash (docs/boot-contract.md) from the mark's pixels (generate-logo.py).

  boot/splash.py PIXELS OUTPUT

m1n1 paints it centred on black for an installed boot entry; the installer shows the same
mark as m1n1's logo (build-artwork.py, logo.bin).
"""
import argparse
import math
from pathlib import Path
import struct


def splash(pixels):
    """OSPL, width and height (u32 LE), then b, g, r, 0 per pixel (XRGB8888), top row first."""
    size = math.isqrt(len(pixels) // 4)
    if size == 0 or size * size * 4 != len(pixels):
        raise ValueError('Expected a square RGBA raster')
    out = bytearray(len(pixels))
    out[0::4], out[1::4], out[2::4] = pixels[2::4], pixels[1::4], pixels[0::4]
    return struct.pack('<4sII', b'OSPL', size, size) + bytes(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('pixels', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    args.output.write_bytes(splash(args.pixels.read_bytes()))


if __name__ == '__main__':
    main()
