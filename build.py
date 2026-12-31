#!/usr/bin/env python3
"""One Arch Linux ARM release: Arch Linux ARM with systemd, the root as a block image.

Its Base edition: a headless system, only its root, Arch Linux ARM's own packages with Orchard's
few additions (the overlay: boot and USB services, SSH's settings, Wi-Fi's, sudo for wheel). The
root holds no kernel: the installer takes everything else from the build of orchard the user
chooses, and installs the kernel as the root's package (linux-orchard-PLATFORM, from
OrchardLinux/packages) with pacman -U; the root's pacman keeps updating it from Orchard's package
repository, which /etc/pacman.conf lists first (base/install-base). Its artwork
(boot/build-artwork.py) is a plain mark: the boot splash in the root, which m1n1 paints when the
system starts, and on 64-bit the release's logo, which m1n1 shows while it installs.
"""
import argparse
import gzip
import io
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import tarfile
import tempfile

from snapshot import command as orchard_command, revision as orchard_revision, root as orchard_root, sha

PROJECT = Path(__file__).resolve().parent
OVERLAY = PROJECT / 'overlay'
# The root architectures (orchard's names): aarch64, and armv7 (Arch Linux ARM's armv7h) for
# orchard's 32-bit boards.
ARCHITECTURES = ('aarch64', 'armv7')
# Our units, started on every boot (systemctl enable, as files).
UNITS = ('orchard-platform.service', 'orchard-splash.service', 'orchard-ready.service',
         'orchard-pacman-init.service')
# The boot splash: m1n1 paints it when an entry starts (orchard docs/boot-contract.md, Splash).
SPLASH_PATH = 'usr/share/orchard/splash'
# The device's name on the network: Arch Linux ARM, btw.
HOSTNAME = 'arch-btw'


def mode(name):
    """An overlay file's mode: helpers run, sudo reads its rules only when nobody else may."""
    if name.startswith('usr/libexec/'):
        return 0o755
    return 0o440 if name.startswith('etc/sudoers.d/') else 0o644


def overlay(version, splash):
    """{path: (bytes, mode)}: what this repository adds to Arch Linux ARM's root."""
    result = {}
    for path in OVERLAY.rglob('*'):
        if path.is_symlink():
            raise ValueError('Source overlay must not contain links')
        if path.is_file():
            name = path.relative_to(OVERLAY).as_posix()
            result[name] = (path.read_bytes(), mode(name))
    result.update({
        'etc/orchard/release.json': (json.dumps({'protocol': 1, 'release': version}).encode(), 0o644),
        'etc/hostname': (HOSTNAME.encode() + b'\n', 0o644),
        'etc/hosts': (f'127.0.0.1 localhost\n127.0.1.1 {HOSTNAME}\n::1 localhost\n'.encode(), 0o644),
        SPLASH_PATH: (Path(splash).read_bytes(), 0o644),
    })
    return result


def root_archive(base, base_receipt, artwork, output, version, arch='aarch64'):
    record = json.loads(base_receipt.read_text())
    if base.is_symlink() or base.stat().st_size != record['bytes'] or sha(base) != record['sha256']:
        raise ValueError('Arch Linux ARM base differs from receipt')
    if record.get('system') != 'archlinuxarm' or record.get('architecture') != arch:
        raise ValueError(f'The base is {record.get("system")} {record.get("architecture")}, not archlinuxarm {arch}')
    additions = overlay(version, Path(artwork) / 'splash')
    seen, dirs = set(), set()
    expanded = count = 0
    path = output / 'rootfs.tar.gz'
    with path.open('xb') as raw, gzip.GzipFile(fileobj=raw, mode='wb', filename='', mtime=0, compresslevel=1) as compressed:
        with tarfile.open(fileobj=compressed, mode='w|') as target:
            def add(member, data=None):
                nonlocal expanded, count
                if member.name in seen:
                    raise ValueError('Duplicate output member: ' + member.name)
                seen.add(member.name)
                if member.isdir():
                    dirs.add(member.name)
                expanded += member.size
                count += 1
                target.addfile(member, io.BytesIO(data) if data is not None else None)

            with tarfile.open(base, 'r|gz') as source:
                for member in source:
                    name = str(PurePosixPath(member.name))
                    if name == '.':
                        continue
                    if name.startswith('/') or '..' in PurePosixPath(name).parts:
                        raise ValueError('Unsafe base member')
                    if name.startswith('usr/lib/modules/'):
                        raise ValueError("The base has kernel modules; orchard's kernel package brings them")
                    # /dev, /proc, /sys and /run arrive at boot; their directories stay.
                    if name in additions or any(name.startswith(p + '/') for p in ('dev', 'proc', 'sys', 'run')):
                        continue
                    if name.startswith(('root/.ssh/', 'etc/ssh/ssh_host_', '.orchard-')):
                        raise ValueError('Private/reserved input member: ' + name)
                    if not (member.isdir() or member.isfile() or member.issym() or member.islnk()):
                        raise ValueError('Special base member: ' + name)
                    member.name = name
                    # A POSIX base names long paths in a pax record, which outranks the name; its
                    # other records (a file capability) go on with the file.
                    member.pax_headers = {key: value for key, value in member.pax_headers.items()
                                          if key not in ('path', 'size')}
                    if name == 'root':
                        member.mode = 0o700
                    add(member, source.extractfile(member).read() if member.isfile() else None)

            def parents(name):
                for parent in reversed(PurePosixPath(name).parents):
                    parent = str(parent)
                    if parent == '.':
                        continue
                    if parent in seen:
                        if parent not in dirs:
                            raise ValueError('Non-directory overlay parent: ' + parent)
                        continue
                    member = tarfile.TarInfo(parent)
                    member.type, member.mode = tarfile.DIRTYPE, 0o755
                    add(member)

            for name, (data, mode) in sorted(additions.items()):
                parents(name)
                member = tarfile.TarInfo(name)
                member.mode, member.size = mode, len(data)
                add(member, data)
            for unit in UNITS:
                name = 'etc/systemd/system/multi-user.target.wants/' + unit
                parents(name)
                member = tarfile.TarInfo(name)
                member.type, member.mode, member.linkname = tarfile.SYMTYPE, 0o777, '/usr/lib/systemd/system/' + unit
                add(member)
    result = {'schema': 2, 'kind': 'rootfs', 'release': version, 'architecture': arch, 'system': 'archlinuxarm',
              'bytes': path.stat().st_size, 'sha256': sha(path), 'compression': 'gzip',
              'expanded_bytes': expanded, 'members': count, 'base_sha256': record['sha256']}
    (output / 'rootfs.json').write_text(json.dumps(result, indent=2) + '\n')
    return result


def table(name, row):
    return '\n[' + name + ']\n' + ''.join(k + ' = ' + json.dumps(v) + '\n' for k, v in row.items())


def receipt(path):
    return {'file': path.name, 'bytes': path.stat().st_size, 'sha256': sha(path)}


GIB = 1 << 30
# Room on top of the installed root for what updates add (orchard docs/distribution-contract.md,
# Space a system needs): pacman downloads an update's packages into its cache before it installs them.
UPDATE_ROOM = GIB
STEP = 500_000_000          # minimum_bytes is rounded up to half gigabytes
RECOMMENDED = 4_000_000_000


def space(root_map):
    """[install]'s minimum_bytes and recommended_bytes, from the root as built (ROOT_MAP, the
    image's root.map.json): what it restores plus the update room, never less than its file
    system, rounded up to half a gigabyte; and the recommendation, never below that."""
    record = json.loads(Path(root_map).read_text())
    restored, filesystem = record['restored_bytes'], record['blocks'] * record['block_size']
    minimum = -(-max(restored + UPDATE_ROOM, filesystem) // STEP) * STEP
    return {'minimum_bytes': minimum, 'recommended_bytes': max(RECOMMENDED, minimum)}


def manifests(output, version, root, arch='aarch64'):
    """release.toml (orchard's schema 2) and the index that pins it: the root, how to install it, the logo.

    ROOT is orchard.image.root_image's table. distro is orchard.toml's name; the system is
    Arch Linux ARM, installed beside other systems in /archlinuxarm by default. A 32-bit
    release has no logo: orchard's 32-bit boards start without m1n1's install screen.
    """
    document = ('schema = 2\nkind = "orchard.install"\ndistro = "archlinuxarm"\n'
                'name = "Arch Linux ARM"\nversion = ' + json.dumps(version) + '\n'
                'architecture = ' + json.dumps(arch) + '\n')
    # base = "pacman": the installer installs orchard's kernel package with the root's pacman.
    # ready: orchard-ready's file, once SSH, the USB network and serial console are up.
    document += table('install', {'default_root': '/archlinuxarm', 'base': 'pacman', 'ready': '/run/orchard-ready',
                                  **space(output / 'root.map.json')})
    # The one regular user gets its password at install (it is in wheel, which sudo lets in);
    # no lock screen, so no PIN.
    document += table('install.account', {'user': 'tablet', 'password': True, 'pin': False,
                                          'passwordless_sudo': False})
    document += table('root', {key: value for key, value in root.items() if key != 'map'})
    document += table('root.map', root['map'])
    if arch == 'aarch64':
        # The mark, which orchard's m1n1 shows while the system installs (logo.bin, beside it).
        document += table('logo', receipt(output / 'logo.bin'))
    path = output / 'release.toml'
    path.write_text(document)
    (output / 'index.toml').write_text('schema = 2\nkind = "orchard.index"\ndistro = "archlinuxarm"\n'
                                       + table('release', receipt(path)))
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    for name in ('base', 'base-receipt', 'artwork', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--version', required=True)
    parser.add_argument('--arch', choices=ARCHITECTURES, default='aarch64', help="the root's architecture")
    parser.add_argument('--orchard', type=Path, help='orchard snapshot (default: ORCHARD_CHECKOUT, then .orchard)')
    args = parser.parse_args()
    if args.output.exists() or args.output.is_symlink():
        parser.error('Choose a new output directory')
    orchard = orchard_root(args.orchard)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.archlinuxarm-build-', dir=args.output.parent) as temp:
        output = Path(temp) / 'release'
        output.mkdir()
        root_archive(args.base, args.base_receipt, args.artwork, output, args.version, args.arch)
        orchard_command(orchard, 'image.root_image', output / 'rootfs.tar.gz', '--output', output)
        root = json.loads((output / 'root-image.json').read_text())
        if args.arch == 'aarch64':
            shutil.copyfile(args.artwork / 'logo.bin', output / 'logo.bin')
        manifests(output, args.version, root, args.arch)
        (output / 'build-receipt.json').write_text(json.dumps({'distro': 'archlinuxarm', 'system': 'archlinuxarm',
            'version': args.version, 'architecture': args.arch, 'orchard': orchard_revision(orchard),
            'base': json.loads(args.base_receipt.read_text()),
            'artwork': {name: receipt(args.artwork / name) for name in ('splash', 'logo.bin')},
            'physical_device_operations_performed': False, 'hardware_validated': False}, indent=2) + '\n')
        shutil.rmtree(output / '.work', ignore_errors=True)
        os.rename(output, args.output)
    print('Candidate assembled, not hardware-qualified:', args.output)


if __name__ == '__main__':
    main()
