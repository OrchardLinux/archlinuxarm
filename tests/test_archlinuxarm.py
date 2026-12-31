"""Arch Linux ARM: its base recipe, root, release manifest and audit, from a fake base. No builds."""
import importlib.util
import inspect
import io
import json
from pathlib import Path
import shutil
import struct
import tarfile
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from orchard.image.publish import publish
from orchard.manifests import validate

PROJECT = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, PROJECT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


alarm = load('alarm_build', 'build.py')
audit = load('alarm_audit', 'audit.py')
base = load('alarm_base', 'build_base.py')
ROOT_MAP = {'format': 1, 'block_size': 4096, 'blocks': 219_727, 'restored_bytes': 300_000_000, 'ranges': []}
WANTS = 'etc/systemd/system/'
PACKAGES = {name: '1.0-1' for name in audit.REQUIRED + ('base', 'bash')}
PACMAN_CONF = ('[options]\nArchitecture = auto\n\n' + audit.ORCHARD_REPOSITORY +
               'Include = /etc/pacman.d/mirrorlist\n\n[extra]\nInclude = /etc/pacman.d/mirrorlist\n')
ELF = {'aarch64': b'\x7fELF\x02\x01\x01' + bytes(11) + b'\xb7\x00', 'armv7': b'\x7fELF\x01\x01\x01' + bytes(11) + b'\x28\x00'}


def fake_base(path, arch='aarch64', packages=PACKAGES, drop=()):
    """An Arch Linux ARM base as build_base.py leaves it, with what the audit looks at."""
    loader = audit.ARCHITECTURES[arch]['loader']
    files = {
        'usr/lib/os-release': b'NAME="Arch Linux ARM"\nID=archarm\n',
        'etc/pacman.conf': PACMAN_CONF.encode(),
        'etc/archlinuxarm-packages.lock': ''.join(f'{n} {v}\n' for n, v in sorted(packages.items())).encode(),
        **{f'var/lib/pacman/local/{n}-{v}/desc': f'%NAME%\n{n}\n\n%VERSION%\n{v}\n\n'.encode()
           for n, v in packages.items()},
        'etc/ssh/sshd_config': b'Include /etc/ssh/sshd_config.d/*.conf\n',
        'etc/shadow': b'root:*:20000::::::\ntablet:!:20000:0:99999:7:::\n',
        'etc/passwd': b'root:x:0:0::/root:/usr/bin/bash\nnobody:x:65534:65534:Kernel Overflow User:/:/usr/bin/nologin\n'
                      b'tablet:x:1000:1000::/home/tablet:/bin/bash\n',
        'etc/group': b'root:x:0:root\nwheel:x:998:tablet\ntablet:x:1000:\n', 'etc/machine-id': b'',
        'etc/hostname': b'builder\n', loader: ELF[arch],
        'usr/lib/iwd/iwd': ELF[arch],
        'usr/lib/bluetooth/bluetoothd': ELF[arch],
        # orchard-keyring's: the key of Orchard's repository.
        'usr/share/pacman/keyrings/orchard.gpg': b'-----BEGIN PGP PUBLIC KEY BLOCK-----\n',
        'usr/share/pacman/keyrings/orchard-trusted': f'{audit.ORCHARD_KEY}:4:\n'.encode(),
        **{'usr/bin/' + name: b'#!/bin/sh\n' for name in audit.BOOT_ENTRIES_COMMANDS + (
            'resize2fs', 'fsck.vfat', 'chpasswd', 'python3', 'sshd', 'iwctl', 'sudo', 'loginctl', 'bluetoothctl')},
    }
    links = {'lib': 'usr/lib', 'bin': 'usr/bin', 'sbin': 'usr/bin', 'usr/sbin': 'bin',
             'usr/bin/init': '../lib/systemd/systemd',
             'etc/resolv.conf': '../run/systemd/resolve/stub-resolv.conf',
             WANTS + 'getty.target.wants/serial-getty@ttyGS0.service': '/usr/lib/systemd/system/serial-getty@.service',
             WANTS + 'multi-user.target.wants/sshd.service': '/usr/lib/systemd/system/sshd.service',
             WANTS + 'multi-user.target.wants/iwd.service': '/usr/lib/systemd/system/iwd.service',
             WANTS + 'bluetooth.target.wants/bluetooth.service': '/usr/lib/systemd/system/bluetooth.service',
             WANTS + 'multi-user.target.wants/systemd-networkd.service':
                 '/usr/lib/systemd/system/systemd-networkd.service',
             WANTS + 'sysinit.target.wants/systemd-resolved.service':
                 '/usr/lib/systemd/system/systemd-resolved.service'}
    with tarfile.open(path, 'w:gz') as archive:
        def add(name, kind=tarfile.DIRTYPE, data=b'', link='', mode=0o755):
            if name in drop:
                return
            member = tarfile.TarInfo(name)
            member.type, member.mode, member.size, member.linkname = kind, mode, len(data), link
            if name.startswith('home/tablet'):
                member.uid = member.gid = 1000
            archive.addfile(member, io.BytesIO(data) if kind == tarfile.REGTYPE else None)
        directories = {'.', 'dev', 'proc', 'run', 'home', 'home/tablet', 'root'}
        for name in [*files, *links]:
            parent = Path(name).parent
            while str(parent) != '.':
                directories.add(str(parent))
                parent = parent.parent
        for directory in sorted(directories):
            add(directory)
        add('dev/null', tarfile.CHRTYPE)  # dropped: /dev arrives at boot
        for name, data in files.items():
            add(name, tarfile.REGTYPE, data, mode=0o600 if name == 'etc/shadow' else 0o644)
        for name, target in links.items():
            add(name, tarfile.SYMTYPE, link=target)
    receipt = path.with_name(path.name + '.json')
    receipt.write_text(json.dumps({'bytes': path.stat().st_size, 'sha256': alarm.sha(path), 'architecture': arch,
                                   'system': 'archlinuxarm'}))
    return receipt


def fake_artwork(directory):
    """What boot/build-artwork.py makes: a 2x2 splash and a logo of m1n1's size."""
    directory.mkdir()
    (directory / 'splash').write_bytes(b'OSPL' + (2).to_bytes(4, 'little') * 2 + bytes(16))
    (directory / 'logo.bin').write_bytes(audit.LOGO_MAGIC + bytes(audit.LOGO_BYTES - 16))
    return directory


def release(output, version='0.1.0', arch='aarch64', **kwargs):
    """The release build.py writes, with a fake block image in place of orchard's."""
    receipt = fake_base(output / 'base.tar.gz', arch, **kwargs)
    artwork = fake_artwork(output / 'artwork')
    release = output / 'release'
    release.mkdir()
    record = alarm.root_archive(output / 'base.tar.gz', receipt, artwork, release, version, arch)
    if arch == 'aarch64':
        shutil.copyfile(artwork / 'logo.bin', release / 'logo.bin')
    (release / 'root.blocks.zst').write_bytes(b'blocks')
    (release / 'root.map.json').write_text(json.dumps(ROOT_MAP))
    root = {**alarm.receipt(release / 'root.blocks.zst'), 'compression': 'zstd', 'format': 'blocks',
            'expanded_bytes': 100, 'members': 3, 'map': alarm.receipt(release / 'root.map.json')}
    return release, record, alarm.manifests(release, version, root, arch)


# newuidmap's capability as shadow's package sets it (cap_setuid=ep): vfs_cap_data, revision 2.
SETUID_CAPABILITY = struct.pack('<5I', 0x02000001, 1 << 7, 0, 0, 0)
CAPABILITY = 'SCHILY.xattr.security.capability'


def with_capability(base_path, receipt, long_name):
    """The base as build_base.py's POSIX tar leaves it: newuidmap's capability in a pax record, and a
    long path named by a pax record as GNU tar writes it (./ first)."""
    with tarfile.open(base_path) as archive:
        members = [(m, archive.extractfile(m).read() if m.isfile() else None) for m in archive]
    with tarfile.open(base_path, 'w:gz', format=tarfile.PAX_FORMAT) as archive:
        for member, data in members:
            archive.addfile(member, io.BytesIO(data) if data is not None else None)
        for name, caps in (('usr/bin/newuidmap', SETUID_CAPABILITY), ('./' + long_name, None)):
            member = tarfile.TarInfo(name)
            member.size, member.mode = 3, 0o755
            if caps:
                member.pax_headers = {CAPABILITY: caps.decode('utf-8', 'surrogateescape')}
            archive.addfile(member, io.BytesIO(b'elf'))
    record = json.loads(receipt.read_text())
    record.update(bytes=base_path.stat().st_size, sha256=alarm.sha(base_path))
    receipt.write_text(json.dumps(record))


class ArchLinuxARMRelease(unittest.TestCase):
    def test_file_capabilities_reach_the_root(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            base_path = output / 'base.tar.gz'
            receipt = fake_base(base_path)
            long_name = 'usr/share/' + 'x' * 120
            with_capability(base_path, receipt, long_name)
            release = output / 'release'
            release.mkdir()
            alarm.root_archive(base_path, receipt, fake_artwork(output / 'artwork'), release, '0.1.0')
            with tarfile.open(release / 'rootfs.tar.gz') as archive:
                caps = archive.getmember('usr/bin/newuidmap').pax_headers[CAPABILITY]
                self.assertEqual(caps.encode('utf-8', 'surrogateescape'), SETUID_CAPABILITY)
                # The long path under its normalized name, not the base's ./ one.
                self.assertIn(long_name, archive.getnames())
                self.assertNotIn('./' + long_name, archive.getnames())

    def test_the_root_has_ssh_serial_wifi_and_the_orchard_repository(self):
        with tempfile.TemporaryDirectory() as directory:
            output, record, _ = release(Path(directory))
            with tarfile.open(output / 'rootfs.tar.gz') as archive:
                names = archive.getnames()
                read = lambda name: archive.extractfile(name).read()
                self.assertEqual(read('etc/hostname'), b'arch-btw\n')
                self.assertEqual(archive.getmember(WANTS + 'multi-user.target.wants/orchard-ready.service').linkname,
                                 '/usr/lib/systemd/system/orchard-ready.service')
                self.assertEqual(archive.getmember(WANTS + 'multi-user.target.wants/orchard-pacman-init.service')
                                 .linkname, '/usr/lib/systemd/system/orchard-pacman-init.service')
                self.assertEqual(read('usr/libexec/orchard-console'),
                                 (PROJECT / 'overlay/usr/libexec/orchard-console').read_bytes())
                self.assertTrue(archive.getmember('usr/libexec/orchard-ready').mode & 0o111)
                self.assertEqual(archive.getmember('etc/sudoers.d/10-orchard-wheel').mode, 0o440)
                self.assertIn(b'EnableNetworkConfiguration=true', read('etc/iwd/main.conf'))
                # The base's link to systemd-resolved's stub stays.
                self.assertEqual(archive.getmember('etc/resolv.conf').linkname,
                                 '../run/systemd/resolve/stub-resolv.conf')
                # m1n1 paints it when the system starts.
                self.assertTrue(read('usr/share/orchard/splash').startswith(b'OSPL'))
            self.assertNotIn('dev/null', names)
            self.assertEqual(audit.audit(output)['system'], 'archlinuxarm')

    def test_the_audit_refuses_a_root_without_the_serial_console(self):
        with tempfile.TemporaryDirectory() as directory:
            output, _, _ = release(Path(directory), drop={WANTS + 'getty.target.wants/serial-getty@ttyGS0.service'})
            with self.assertRaises(KeyError):
                audit.audit(output)

    def test_the_audit_refuses_a_root_without_loginctl_for_the_buttons_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            output, _, _ = release(Path(directory), drop={'usr/bin/loginctl'})
            with self.assertRaises(AssertionError):
                audit.audit(output)

    def test_the_audit_refuses_a_root_without_wifi(self):
        with tempfile.TemporaryDirectory() as directory:
            output, _, _ = release(Path(directory), drop={WANTS + 'multi-user.target.wants/iwd.service'})
            with self.assertRaisesRegex(AssertionError, 'iwd.service'):
                audit.audit(output)

    def test_the_audit_refuses_a_usb_network_that_stores_its_dhcp_lease(self):
        with tempfile.TemporaryDirectory() as directory:
            output, _, _ = release(Path(directory))
            path = output / 'rootfs.tar.gz'
            with tarfile.open(path) as archive:
                members = [(m, archive.extractfile(m).read() if m.isfile() else None) for m in archive]
            record = json.loads((output / 'rootfs.json').read_text())
            with tarfile.open(path, 'w:gz') as archive:
                for member, data in members:
                    if member.name == 'usr/lib/systemd/network/50-orchard-usb.network':
                        data = data.replace(b'PersistLeases=no\n', b'')
                        record['expanded_bytes'] -= member.size - len(data)
                        member.size = len(data)
                    archive.addfile(member, io.BytesIO(data) if data is not None else None)
            record.update(bytes=path.stat().st_size, sha256=alarm.sha(path))
            (output / 'rootfs.json').write_text(json.dumps(record))
            with self.assertRaises(AssertionError):
                audit.audit(output)

    def test_the_audit_refuses_a_root_without_orchards_key(self):
        with tempfile.TemporaryDirectory() as directory:
            output, _, _ = release(Path(directory), drop={'usr/share/pacman/keyrings/orchard-trusted'})
            with self.assertRaisesRegex(AssertionError, 'orchard-trusted'):
                audit.audit(output)

    def test_the_audit_refuses_a_root_with_a_kernel_or_the_regulatory_database(self):
        for package in ('linux-aarch64', 'wireless-regdb'):
            with self.subTest(package=package), tempfile.TemporaryDirectory() as directory:
                output, _, _ = release(Path(directory), packages={**PACKAGES, package: '1-1'})
                with self.assertRaisesRegex(AssertionError, package):
                    audit.audit(output)

    def test_the_manifest_installs_with_pacman_and_the_account(self):
        with tempfile.TemporaryDirectory() as directory:
            output, _, path = release(Path(directory))
            manifest = tomllib.loads(path.read_text())
            self.assertEqual((manifest['distro'], manifest['name'], manifest['architecture']),
                             ('archlinuxarm', 'Arch Linux ARM', 'aarch64'))
            self.assertEqual(manifest['install'], {
                'default_root': '/archlinuxarm', 'base': 'pacman', 'ready': '/run/orchard-ready',
                'minimum_bytes': 1_500_000_000, 'recommended_bytes': 4_000_000_000,
                'account': {'user': 'tablet', 'password': True, 'pin': False, 'passwordless_sudo': False}})
            # The mark m1n1 shows while it installs.
            self.assertEqual(manifest['logo'], alarm.receipt(output / 'logo.bin'))
            self.assertFalse(audit.ORCHARDS & manifest.keys())
            validate(manifest)
            if 'repository' not in inspect.signature(publish).parameters:
                self.skipTest("this orchard's publish has no --repository yet")
            hosted = tomllib.loads(publish(output, 'v0.1.0', Path(directory) / 'hosted', distro='archlinuxarm',
                                           repository='OrchardLinux/archlinuxarm').read_text())
            self.assertEqual(hosted['distro'], 'archlinuxarm')
            self.assertEqual(hosted['release']['url'],
                             'https://github.com/OrchardLinux/archlinuxarm/releases/download/v0.1.0/release.toml')

    def test_one_release_holds_both_roots(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            (work / '64').mkdir()
            (work / '32').mkdir()
            arm64, _, _ = release(work / '64')
            armv7, _, path = release(work / '32', arch='armv7')
            manifest = tomllib.loads(path.read_text())
            self.assertEqual(manifest['architecture'], 'armv7')
            # orchard's 32-bit boards start without m1n1's install screen.
            self.assertNotIn('logo', manifest)
            validate(manifest)
            self.assertEqual(audit.audit(armv7)['pacman_architecture'], 'armv7h')
            if 'repository' not in inspect.signature(publish).parameters:
                self.skipTest("this orchard's publish has no --repository yet")
            hosted = tomllib.loads(publish([arm64, armv7], 'v0.1.0', work / 'hosted', distro='archlinuxarm',
                                           repository='OrchardLinux/archlinuxarm').read_text())
            self.assertTrue(hosted['release']['url'].endswith('/release.toml'))
            self.assertTrue(hosted['releases']['armv7']['url'].endswith('/release-armv7.toml'))

    def test_the_audit_refuses_a_root_of_the_other_architecture(self):
        with tempfile.TemporaryDirectory() as directory:
            output, _, _ = release(Path(directory))
            record = json.loads((output / 'rootfs.json').read_text())
            record['architecture'] = 'armv7'
            (output / 'rootfs.json').write_text(json.dumps(record))
            with self.assertRaises(AssertionError):
                audit.audit(output)

    def test_the_audit_refuses_a_release_without_the_logo(self):
        with tempfile.TemporaryDirectory() as directory:
            output, _, path = release(Path(directory))
            (output / 'logo.bin').write_bytes(b'not a logo')
            with self.assertRaises(AssertionError):
                audit.audit(output)


class ArchLinuxARMBase(unittest.TestCase):
    def test_the_base_export_keeps_file_capabilities_and_no_other_attribute(self):
        self.assertEqual(base.EXPORT[-2:], ['--xattrs', '--xattrs-include=security.capability'])
        self.assertIn('--format=posix', base.EXPORT)
        source = (PROJECT / 'build_base.py').read_text()
        # The native export and the one inside the container alike.
        self.assertIn("command = [*EXPORT, '-C', str(root), '-cf', '-', '.']", source)
        self.assertIn("f'\\n{shlex.join(EXPORT)} -C {ROOT} -cf - . >&3\\n'", source)
        self.assertEqual(source.count("'tar', '--numeric-owner', '--one-file-system'"), 1)

    def test_the_recipe_installs_with_pacman_and_no_kernel(self):
        recipe = (PROJECT / 'base/install-base').read_text()
        self.assertIn('pacman --root "$root" --hookdir "$hooks" -S --noconfirm $packages', recipe)
        self.assertNotIn('rbind', recipe)
        self.assertNotRegex(recipe, r'(?m)^\s*mount\b')   # pacman mounts nothing, nor does the recipe
        included = next(line for line in recipe.splitlines() if line.startswith('packages=')).split("'")[1].split()
        for package in ('base', 'archlinuxarm-keyring', 'openssh', 'iwd', 'bluez', 'bluez-utils', 'sudo', 'python'):
            self.assertIn(package, included)
        for package in included:
            self.assertFalse(package.startswith(('linux', 'mkinitcpio', 'wireless-regdb')) or 'firmware' in package,
                             package)
        self.assertIn('rm -f "$root"/etc/ssh/ssh_host_*', recipe)
        self.assertNotIn('TrustAll', recipe)
        self.assertIn('orchard-keyring', included)
        # [orchard] is its signed copy, in the root and in the build, trusted by the key's fingerprint.
        self.assertEqual(recipe.count('SigLevel = Required DatabaseOptional'), 2)
        self.assertEqual(recipe.count('releases/download/orchard-$arch'), 2)
        self.assertIn('pacman-key --lsign-key "$orchard_key"', recipe)
        self.assertIn('orchard_key=3487317EC3E52603C54B6743B2E8B9F67D52036B', recipe)

    def test_native_aarch64_base_runs_the_recipe_in_the_pinned_image(self):
        commands = self.native('aarch64')
        self.assertEqual(commands[0][0], 'skopeo')
        self.assertTrue(commands[0][-2].startswith('docker://docker.io/arch4edu/archlinuxarm@sha256:'))

    def test_native_armv7_base_runs_the_recipe_in_the_pinned_bootstrap(self):
        pin = json.loads(base.BOOTSTRAP.read_text())
        with patch.object(base, 'bootstrap', return_value=(Path('/cache/alarm.tar.gz'), pin)):
            commands = self.native('armv7')
        self.assertEqual(commands[0][:3], ['tar', '--numeric-owner', '-xpzf'])
        self.assertTrue(commands[1][0].endswith('ci/qemu-arm'))
        self.assertIn('ARCH=armv7h', next(c for c in commands if c[0] == 'chroot' and len(c) > 3))

    def native(self, arch):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            commands = []
            def run(command, **kwargs):
                commands.append(command)
                if command[0] in ('umoci', 'tar'):
                    (work / 'bundle/rootfs/etc').mkdir(parents=True, exist_ok=True)
            with patch.object(base.os, 'geteuid', return_value=0), \
                 patch.object(base.platform, 'system', return_value='Linux'), \
                 patch.object(base.platform, 'machine', return_value='aarch64'), \
                 patch.object(base.shutil, 'which', return_value='/tool'), \
                 patch.object(base.os, 'mknod', side_effect=lambda path, *_: Path(path).touch(), create=True), \
                 patch.object(base.subprocess, 'run', side_effect=run):
                root, image = base.native_root(work, arch)
            self.assertEqual(root, work / 'bundle/rootfs/archroot')
            recipe = next(command for command in commands if command[0] == 'chroot' and len(command) > 3)
            self.assertEqual(recipe[:3], ['chroot', str(work / 'bundle/rootfs'), '/usr/bin/env'])
            self.assertIn('pacman', recipe[-1])
            return commands

    def test_the_armv7_bootstrap_is_pinned_and_signed(self):
        pin = json.loads(base.BOOTSTRAP.read_text())
        self.assertEqual(pin['architecture'], 'armv7h')
        self.assertRegex(pin['sha256'], '^[0-9a-f]{64}$')
        self.assertEqual(pin['signer'], '68B3537F39A313B3E574D06777193F152BDBE6A6')
        self.assertTrue((PROJECT / 'base/armv7/archlinuxarm-build.asc').read_text().startswith(
            '-----BEGIN PGP PUBLIC KEY BLOCK-----'))


if __name__ == '__main__':
    unittest.main()
