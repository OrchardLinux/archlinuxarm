#!/usr/bin/env python3
"""The boot artwork as data for orchard's m1n1: the boot splash and the m1n1 logo.

  boot/build-artwork.py --output DIR

DIR/splash is orchard's boot splash (docs/boot-contract.md), which m1n1 paints
for an installed boot entry: the root carries it as /usr/share/orchard/splash.
DIR/logo.bin is m1n1's custom logo payload (m1n1_logo_256128: RGBA on black,
256x256 then 128x128), the release's logo, which the installer puts directly
after m1n1, so the install shows the same mark. Needs rsvg-convert; no m1n1
build.
"""
import argparse
import importlib.util
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOGO_MAGIC = b'm1n1_logo_256128'


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace('-', '_'), HERE / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists() or args.output.is_symlink():
        parser.error('Choose a new output directory')
    logo, splash = load('generate-logo'), load('splash')
    size = json.loads((HERE / 'artwork/presentation.json').read_text())['size']
    args.output.mkdir(parents=True)
    (args.output / 'splash').write_bytes(splash.splash(logo.rgba(size)))
    (args.output / 'logo.bin').write_bytes(LOGO_MAGIC + logo.rgba(256) + logo.rgba(128))
    print(f'Built {args.output}/splash and {args.output}/logo.bin')


if __name__ == '__main__':
    main()
