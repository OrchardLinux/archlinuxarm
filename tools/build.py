#!/usr/bin/env python3
"""orchard build's entry (orchard.toml [release]): Arch Linux ARM's base, then its release.

orchard runs it as `tools/build.py --version VERSION --output DIRECTORY --inputs FILE
[--platform NAME ... | --platform all] [--arch aarch64|armv7]` in this checkout. A release is its
root: Arch Linux ARM installed by pacman (build_base.py), with this repository's additions
(build.py); and on 64-bit its logo. The artwork (boot/build-artwork.py) gives the root its boot
splash and the release its logo. The platforms choose only the root's architecture: the selected
platforms' (apple-armv7: armv7), else --arch, else aarch64. The installer takes the kernel, boards,
loaders and install tools from the orchard build the user chooses, and installs the kernel as the
root's pacman package. The base and artwork
land in out/components/NAME/KEY/, keyed by the files they are made from, so a build redoes them
only when they change. The release takes none of orchard's parts (orchard.toml inputs = []);
orchard build still hands over its inputs document (--inputs FILE), which says the architecture.
This script never runs the orchard command. The release itself is always assembled anew.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
import snapshot  # noqa: E402  orchard's snapshot and commands; none of its Python
# What each component is made from, relative to this checkout.
INPUTS = {
    'base': ['build_base.py', 'base/Containerfile', 'base/install-base'],
    'base-armv7': ['build_base.py', 'base/armv7', 'base/install-base'],
    'artwork': ['boot/build-artwork.py', 'boot/generate-logo.py', 'boot/splash.py', 'boot/artwork'],
}
# The root architectures: armv7 (Arch Linux ARM's armv7h) runs its packages' scripts in 32-bit
# ARM code, so it builds where the CPU or qemu-arm runs that (build_base.py).
ARCHITECTURES = ('aarch64', 'armv7')


def python(*argv):
    print('+', sys.executable, ' '.join(map(str, argv)), flush=True)
    subprocess.run([sys.executable, *map(str, argv)], cwd=PROJECT, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--version', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--platform', action='append', default=[],
                        help="the platforms (repeat), or all; orchard passes the selection; they choose only the "
                        "root's architecture")
    parser.add_argument('--arch', choices=sorted(set(snapshot.ARCHITECTURES.values())),
                        help="the root's architecture (default: the selected platforms', else aarch64)")
    parser.add_argument('--orchard', type=Path, help='orchard snapshot (default: ORCHARD_CHECKOUT, then .orchard)')
    parser.add_argument('--inputs', type=Path, help="orchard's inputs document, as orchard.inputs writes it "
                        '(orchard build hands it over)')
    args = parser.parse_args()
    orchard = snapshot.root(args.orchard)
    if 'all' in args.platform and len(args.platform) > 1:
        parser.error('--platform all builds every platform and combines with no other')
    known = snapshot.platforms(orchard)
    named = [name for name in args.platform if name != 'all']
    unknown = sorted(set(named) - set(known))
    if unknown:
        parser.error(f'unknown platform {", ".join(unknown)}; orchard describes {", ".join(known)}')
    architectures = {known[name] for name in named} | ({args.arch} if args.arch else set())
    if len(architectures) > 1:
        parser.error('one release has one root: choose platforms of one architecture')
    arch = architectures.pop() if architectures else 'aarch64'
    if arch not in ARCHITECTURES:
        parser.error(f'Arch Linux ARM is built for {", ".join(ARCHITECTURES)}, not {arch}')
    if args.inputs is not None and args.inputs.is_file():
        document = json.loads(args.inputs.read_text())
        if (document.get('architecture') == 'arm') != (arch == 'armv7'):
            parser.error(f'{args.inputs} is for another root architecture than {arch}')
    name = 'base' if arch == 'aarch64' else 'base-' + arch
    base = snapshot.component(name, INPUTS[name],
                              lambda path, work: python('build_base.py', '--arch', arch, '--output', path),
                              artifact='base.tar.gz')
    artwork = snapshot.component('artwork', INPUTS['artwork'],
                                 lambda path, work: python('boot/build-artwork.py', '--output', path),
                                 artifact='artwork')
    python('build.py', '--arch', arch, '--base', base, '--base-receipt', base.with_name(base.name + '.json'),
           '--artwork', artwork, '--orchard', orchard, '--version', args.version, '--output', args.output)
    python('audit.py', args.output, '--orchard', orchard)


if __name__ == '__main__':
    main()
