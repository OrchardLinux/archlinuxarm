#!/usr/bin/env python3
"""Build Arch Linux ARM's base from its signed mirrors: Podman locally, native OCI/chroot in CI.

base/install-base runs pacman in a pinned Arch Linux ARM environment and leaves the base in
/archroot. aarch64 builds in the digest-pinned image of base/Containerfile; armv7h in Arch Linux
ARM's official root archive of one dated build, pinned by size, sha256 and signature in
base/armv7/bootstrap.json. pacman's install scripts run in the root they install, so the
environment must run the root's code: aarch64 on any ARM64 host, armv7h where the CPU runs
32-bit ARM code or qemu-arm does it for the kernel (binfmt_misc; ci/qemu-arm sets that up).
pacman mounts nothing, so neither needs privileges beyond the container's or the chroot's root.
"""
import argparse
import gzip
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import stat
import subprocess
import tempfile
from urllib.request import urlopen

from snapshot import sha

PROJECT = Path(__file__).resolve().parent
RECIPE = PROJECT / 'base'
BOOTSTRAP = RECIPE / 'armv7/bootstrap.json'
# Where the recipe leaves the root inside the build environment.
ROOT = '/archroot'
# The root as a tar, with the file capabilities its packages set (shadow's newuidmap and newgidmap,
# ...): pacman wrote them as security.capability, which tar keeps only when asked, in a POSIX archive.
# Only those: the build host's SELinux labels have no place in the root. No per-file atime, ctime or
# sub-second mtime records, so the archive is otherwise as before.
EXPORT = ['tar', '--numeric-owner', '--one-file-system', '--format=posix',
          '--pax-option=delete=atime,delete=ctime,delete=mtime', '--xattrs', '--xattrs-include=security.capability']
# Per root architecture: pacman's name for it, the environment's platform, and the receipt's
# description.
ARCHITECTURES = {
    'aarch64': {'pacman': 'aarch64', 'platform': 'linux/arm64',
                'base': 'Arch Linux ARM aarch64 by pacman from its signed mirrors, no kernel'},
    'armv7': {'pacman': 'armv7h', 'platform': 'linux/arm/v7',
              'base': 'Arch Linux ARM armv7h by pacman from its signed mirrors, no kernel'},
}


def pinned(recipe):
    """The one digest-pinned image RECIPE's Containerfile starts FROM."""
    matches = re.findall(r'^FROM (\S+@sha256:[0-9a-f]{64})$', (recipe / 'Containerfile').read_text(), re.MULTILINE)
    if len(matches) != 1:
        raise ValueError('Expected one digest-pinned base image')
    return matches[0]


def fetch(urls, path, limit, digest):
    """PATH with the pinned bytes (sha256 DIGEST, at most LIMIT bytes): the first of URLS that serves
    them, kept for the next build."""
    if path.is_file() and sha(path) == digest:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    failures = []
    for url in urls:
        partial = path.with_name(path.name + '.part')
        try:
            with urlopen(url, timeout=60) as source, partial.open('wb') as output:
                count = 0
                while block := source.read(1 << 20):
                    count += len(block)
                    if count > limit:
                        raise ValueError('larger than its pin')
                    output.write(block)
        except (OSError, ValueError) as error:
            failures.append(f'{url}: {error}')
            partial.unlink(missing_ok=True)
            continue
        if sha(partial) == digest:
            partial.replace(path)
            return path
        partial.unlink()
        failures.append(f'{url}: another build than the pinned one')
    raise ValueError('No source has the pinned file: ' + '; '.join(failures))


def bootstrap(cache):
    """The armv7h environment's archive: downloaded, its bytes and signature checked against the pin."""
    pin = json.loads(BOOTSTRAP.read_text())
    archive = fetch(pin['urls'], cache / Path(pin['urls'][0]).name, pin['bytes'], pin['sha256'])
    signature = fetch(pin['signature_urls'], cache / (archive.name + '.sig'), 16384, pin['signature_sha256'])
    if shutil.which('gpg'):
        # Short paths keep GnuPG's socket within the macOS path limit.
        with tempfile.TemporaryDirectory(prefix='alarm-gpg-') as home:
            command = ['gpg', '--homedir', home, '--batch', '--no-auto-key-retrieve']
            subprocess.run([*command, '--import', str(RECIPE / 'armv7/archlinuxarm-build.asc')],
                           check=True, capture_output=True, timeout=30)
            checked = subprocess.run([*command, '--status-fd', '1', '--verify', str(signature), str(archive)],
                                     check=True, capture_output=True, text=True, timeout=120)
        if not any(line.startswith('[GNUPG:] VALIDSIG ' + pin['signer'] + ' ') for line in checked.stdout.splitlines()):
            raise ValueError('The armv7h bootstrap is not signed by Arch Linux ARM\'s build key')
    else:
        print('No gpg here: the armv7h bootstrap is checked by its pinned sha256 only', flush=True)
    return archive, pin


def native_root(work, arch='aarch64'):
    if os.geteuid() != 0 or platform.system() != 'Linux' or platform.machine() not in ('aarch64', 'arm64'):
        raise ValueError('Native base builds require Linux ARM64 as root')
    for tool in ('skopeo', 'umoci', 'chroot', 'tar', 'mount', 'umount'):
        if not shutil.which(tool):
            raise ValueError('Missing native base tool: ' + tool)
    if arch == 'aarch64':
        image = pinned(RECIPE)
        oci = str(work / 'oci') + ':base'
        subprocess.run(['skopeo', 'copy', '--override-arch', 'arm64', 'docker://' + image, 'oci:' + oci], check=True)
        subprocess.run(['umoci', 'unpack', '--image', oci, str(work / 'bundle')], check=True)
        root = work / 'bundle/rootfs'
    else:
        archive, pin = bootstrap(PROJECT / 'out/bootstrap')
        image = archive.name + '@sha256:' + pin['sha256']
        root = work / 'bundle/rootfs'
        root.mkdir(parents=True)
        subprocess.run(['tar', '--numeric-owner', '-xpzf', str(archive), '-C', str(root)], check=True)
        # This host runs the root's 32-bit code, or qemu-arm does (registered for chroots too).
        subprocess.run([str(PROJECT / 'ci/qemu-arm'), str(root)], check=True)
    resolver = root / 'etc/resolv.conf'
    backup = work / 'resolv.conf'
    present = resolver.exists() or resolver.is_symlink()
    if present:
        resolver.rename(backup)
    mounted = []
    try:
        resolver.write_bytes(Path('/etc/resolv.conf').read_bytes())
        # Match a build container's pseudo-filesystems without exposing host
        # block devices. These mounts are retired before the public tar export.
        for name, filesystem, options in (('dev', 'tmpfs', 'mode=755,nosuid,noexec'),
                                           ('proc', 'proc', 'ro,nosuid,nodev,noexec'),
                                           ('sys', 'sysfs', 'ro,nosuid,nodev,noexec')):
            target = root / name
            target.mkdir(exist_ok=True)
            subprocess.run(['mount', '-t', filesystem, '-o', options, filesystem, str(target)], check=True)
            mounted.append(target)
        for name, minor in (('null', 3), ('zero', 5), ('random', 8), ('urandom', 9)):
            os.mknod(root / 'dev' / name, stat.S_IFCHR | 0o666, os.makedev(1, minor))
        subprocess.run(['chroot', str(root), '/usr/bin/env', 'ARCH=' + ARCHITECTURES[arch]['pacman'],
                        '/bin/sh', '-ec', (RECIPE / 'install-base').read_text()], check=True)
    finally:
        try:
            errors = []
            for target in reversed(mounted):
                try:
                    subprocess.run(['umount', str(target)], check=True)
                except subprocess.CalledProcessError as error:
                    errors.append(error)
            if errors:
                raise RuntimeError('Failed to retire native base mounts') from errors[0]
        finally:
            resolver.unlink(missing_ok=True)
            if present:
                backup.rename(resolver)
    return root / ROOT.lstrip('/'), image


def podman_image(arch):
    """The build environment's image for Podman: the pinned image, or armv7h's archive imported once."""
    if arch == 'aarch64':
        return pinned(RECIPE)
    archive, pin = bootstrap(PROJECT / 'out/bootstrap')
    image = 'localhost/archlinuxarm-bootstrap-armv7h:' + pin['sha256'][:16]
    if subprocess.run(['podman', 'image', 'exists', image], timeout=30).returncode != 0:
        subprocess.run(['podman', 'import', '--arch', 'arm', '--variant', 'v7', str(archive), image],
                       check=True, timeout=900)
    probe = subprocess.run(['podman', 'run', '--rm', '--platform', 'linux/arm/v7', image, '/usr/bin/true'],
                           capture_output=True, text=True, timeout=120)
    if probe.returncode != 0:
        raise ValueError('This Podman machine runs no 32-bit ARM code (no AArch32, no qemu-arm in binfmt_misc): '
                         'build armv7 in CI, or on a Linux ARM64 host natively (--native; ci/qemu-arm)')
    return image


def export(command, path):
    with path.open('xb') as raw, gzip.GzipFile(fileobj=raw, filename='', mode='wb', mtime=0, compresslevel=1) as compressed:
        process = subprocess.Popen(command, stdout=subprocess.PIPE)
        try:
            while chunk := process.stdout.read(1048576):
                compressed.write(chunk)
        finally:
            process.stdout.close()
            result = process.wait()
        if result:
            raise RuntimeError('Base export failed')


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--native', action='store_true', help='use pinned OCI extraction and native chroot, without Podman')
    parser.add_argument('--arch', choices=sorted(ARCHITECTURES), default='aarch64', help="the root's architecture")
    args = parser.parse_args()
    receipt = args.output.with_suffix(args.output.suffix + '.json')
    if args.output.exists() or args.output.is_symlink() or receipt.exists() or receipt.is_symlink():
        parser.error('Choose a new base output path')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.output.parent, prefix='.archlinuxarm-base-') as temp:
        work = Path(temp)
        if args.native:
            root, image = native_root(work, args.arch)
            command = [*EXPORT, '-C', str(root), '-cf', '-', '.']
        else:
            # The environment runs the recipe and hands only the root it made out, as a tar on
            # stdout (the recipe's own output goes to stderr). Nothing is mounted into it.
            image = podman_image(args.arch)
            script = ('exec 3>&1 1>&2\n' + (RECIPE / 'install-base').read_text() +
                      f'\n{shlex.join(EXPORT)} -C {ROOT} -cf - . >&3\n')
            command = ['podman', 'run', '--rm', '--platform', ARCHITECTURES[args.arch]['platform'],
                       '-e', 'ARCH=' + ARCHITECTURES[args.arch]['pacman'], image, '/bin/sh', '-ec', script]
        path = work / 'base.tar.gz'
        export(command, path)
        record = {'bytes': path.stat().st_size, 'sha256': sha(path), 'container_image': image,
                  'architecture': args.arch, 'system': 'archlinuxarm',
                  'containerfile_sha256': sha(RECIPE / 'Containerfile'),
                  'bootstrap_sha256': sha(BOOTSTRAP),
                  'install_recipe_sha256': sha(RECIPE / 'install-base'),
                  'base': ARCHITECTURES[args.arch]['base']}
        os.rename(path, args.output)
        receipt.write_text(json.dumps(record, indent=2) + '\n')
    print('Base exported:', args.output)


if __name__ == '__main__':
    main()
