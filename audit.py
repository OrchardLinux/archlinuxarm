#!/usr/bin/env python3
"""Audit Arch Linux ARM's root and its release manifest without extracting links on the host."""
import argparse
import json
from pathlib import Path, PurePosixPath
import struct
import tarfile
import tomllib

from snapshot import root as orchard_root, sha

HARDWARE = None  # the orchard snapshot; main() sets it, else orchard_root() finds it

# The release is only its root: orchard's parts come from the orchard build the user chooses.
ORCHARDS = {'platforms', 'install_tools', 'pongo', 'm1n1', 'cascadia', 'board_data'}
# Per root architecture: its ELF class and machine, pacman's name for it, and the dynamic loader.
ARCHITECTURES = {
    'aarch64': {'class': 2, 'machine': 183, 'pacman': 'aarch64', 'loader': 'usr/lib/ld-linux-aarch64.so.1'},
    'armv7': {'class': 1, 'machine': 40, 'pacman': 'armv7h', 'loader': 'usr/lib/ld-linux-armhf.so.3'},
}
# Orchard's package repository (OrchardLinux/packages), first in pacman.conf, as base/install-base
# writes it: its signed copy, checked with the key of orchard-keyring (in REQUIRED).
ORCHARD_REPOSITORY = ('[orchard]\nSigLevel = Required DatabaseOptional\n'
                      'Server = https://github.com/OrchardLinux/packages/releases/download/orchard-$arch\n\n[core]\n')
# The key that signs it, which orchard-keyring carries and pacman-key --populate trusts.
ORCHARD_KEY = '3487317EC3E52603C54B6743B2E8B9F67D52036B'
WANTS = 'etc/systemd/system/'
# m1n1's custom logo (release.toml's logo): RGBA on black, 256x256 then 128x128.
LOGO_MAGIC, LOGO_BYTES = b'm1n1_logo_256128', 16 + (256 * 256 + 128 * 128) * 4
# What orchard's boot-entries (boot/initramfs/install/boot-entries) runs, besides shell built-ins.
BOOT_ENTRIES_COMMANDS = ('sh', 'awk', 'tr', 'cat', 'cp', 'mv', 'rm', 'mkdir', 'rmdir', 'od', 'dd', 'cmp',
                         'sha256sum', 'wc', 'head', 'sort', 'sync', 'printf', 'uname', 'mount', 'pacman')
# Packages the system needs: the init, SSH, Wi-Fi, Bluetooth keyboards, the install's finishing step, sudo.
REQUIRED = ('systemd', 'pacman', 'archlinuxarm-keyring', 'orchard-keyring', 'openssh', 'iwd', 'bluez', 'bluez-utils',
            'python', 'e2fsprogs',
            'dosfstools', 'sudo', 'shadow', 'util-linux', 'diffutils')
# Never in the root: a kernel, firmware or initramfs generator (orchard's kernel package brings its
# own), and the regulatory database the kernel package carries (it replaces wireless-regdb).
REFUSED = ('linux-aarch64', 'linux-armv7', 'linux-firmware', 'mkinitcpio', 'wireless-regdb')


def check_elf_arch(data, arch):
    """An ELF file of the root is of the root's architecture."""
    if data[:4] != b'\x7fELF':
        return False
    target = ARCHITECTURES[arch]
    assert data[4] == target['class'] and struct.unpack_from('<H', data, 18)[0] == target['machine']
    return True


def audit(directory):
    manifest = tomllib.loads((directory / 'release.toml').read_text())
    assert manifest['schema'] == 2 and manifest['distro'] == 'archlinuxarm'
    return audit_archlinuxarm(directory, manifest)


def installed(entries):
    """{name: version} of the packages pacman's database lists as installed."""
    result = {}
    for name, (data, _, _) in entries.items():
        parts = PurePosixPath(name).parts
        if len(parts) != 6 or parts[:4] != ('var', 'lib', 'pacman', 'local') or parts[5] != 'desc':
            continue
        fields = data.decode().split('\n\n')
        values = {field.split('\n')[0]: field.split('\n')[1:] for field in fields if field.startswith('%')}
        result[values['%NAME%'][0]] = values['%VERSION%'][0]
    return result


def enabled(entries, unit):
    """Whether UNIT is enabled: a link to it in one of /etc/systemd/system's .wants directories."""
    return any(name.startswith(WANTS) and '.wants/' in name and name.endswith('/' + unit) and link
               for name, (_, _, link) in entries.items())


def audit_archlinuxarm(directory, manifest):
    """Arch Linux ARM's root: its packages, systemd, SSH, Wi-Fi and the USB serial console on every boot."""
    record = json.loads((directory / 'rootfs.json').read_text())
    arch = record['architecture']
    target = ARCHITECTURES[arch]
    rootfile = directory / 'rootfs.tar.gz'
    assert rootfile.stat().st_size == record['bytes'] and sha(rootfile) == record['sha256']
    assert manifest['architecture'] == arch and not ORCHARDS & manifest.keys()
    assert manifest['install']['base'] == 'pacman' and manifest['install']['ready'] == '/run/orchard-ready'
    assert manifest['install']['account'] == {'user': 'tablet', 'password': True, 'pin': False,
                                              'passwordless_sudo': False}
    rows = [manifest['root'], manifest['root']['map']]
    if arch == 'aarch64':
        # The mark, which orchard's m1n1 shows while the system installs.
        rows.append(manifest['logo'])
        logo = (directory / manifest['logo']['file']).read_bytes()
        assert logo.startswith(LOGO_MAGIC) and len(logo) == LOGO_BYTES, 'the logo is m1n1_logo_256128'
    else:
        assert 'logo' not in manifest, "orchard's 32-bit boards show no install logo"
    for row in rows:
        path = directory / row['file']
        assert path.stat().st_size == row['bytes'] and sha(path) == row['sha256'], row['file']
    entries = {}
    size = elf_files = 0
    with tarfile.open(rootfile, 'r|gz') as archive:
        for m in archive:
            assert m.name not in entries
            assert not m.name.startswith('/') and '..' not in PurePosixPath(m.name).parts
            assert m.isfile() or m.isdir() or m.issym() or m.islnk(), m.name
            # Arch's own system accounts own a few files; the one user owns only its home.
            home = m.name == 'home/tablet' or m.name.startswith('home/tablet/')
            assert (m.uid < 1000 and m.gid < 1000) or (home and (m.uid, m.gid) == (1000, 1000)), m.name
            # No kernel or modules, no host keys or keyring, nothing in /dev, /proc, /sys or /run.
            assert not m.name.startswith(('usr/lib/modules/', 'boot/vmlinuz', 'boot/initramfs', 'etc/ssh/ssh_host_',
                                          'root/.ssh/', 'home/tablet/.ssh', 'etc/pacman.d/gnupg', 'dev/',
                                          'proc/', 'sys/', 'run/')), m.name
            data = archive.extractfile(m).read() if m.isfile() else None
            if data is not None:
                elf_files += check_elf_arch(data, arch)
            entries[m.name] = (data, m.mode, m.linkname)
            size += m.size
    assert len(entries) == record['members'] and size == record['expanded_bytes']
    # Merged /usr, Arch's way: /bin, /sbin and /usr/sbin are /usr/bin.
    for name, link in (('bin', 'usr/bin'), ('sbin', 'usr/bin'), ('lib', 'usr/lib'), ('usr/sbin', 'bin')):
        assert entries[name][2] == link, name
    assert entries['usr/bin/init'][2].endswith('lib/systemd/systemd')
    assert entries[target['loader']][2] or entries[target['loader']][0].startswith(b'\x7fELF')
    assert b'Arch Linux ARM' in entries['usr/lib/os-release'][0]
    # pacman: the installer installs orchard's kernel package with it, and reads its database.
    packages = installed(entries)
    for package in REQUIRED:
        assert package in packages, package
    for package in REFUSED:
        assert package not in packages, package
    lock = entries['etc/archlinuxarm-packages.lock'][0].decode().splitlines()
    assert sorted(lock) == sorted(f'{name} {version}' for name, version in packages.items())
    # The installed system keeps getting orchard's kernel package from Orchard's repository,
    # listed before Arch Linux ARM's own, for the root's architecture.
    conf = entries['etc/pacman.conf'][0].decode()
    assert ORCHARD_REPOSITORY in conf and conf.count('[orchard]') == 1
    assert conf.index('[orchard]') < conf.index('[core]') < conf.index('[extra]')
    # Each device makes its own pacman keyring on its first boot, Orchard's key in it: pacman-key
    # --populate takes every keyring in /usr/share/pacman/keyrings.
    keyring = 'usr/share/pacman/keyrings/'
    assert keyring + 'orchard-trusted' in entries and keyring + 'orchard.gpg' in entries, 'orchard-keyring: no orchard-trusted'
    trusted = entries[keyring + 'orchard-trusted'][0].decode()
    assert any(line.split(':')[0] == ORCHARD_KEY for line in trusted.splitlines()), trusted
    assert entries[WANTS + 'multi-user.target.wants/orchard-pacman-init.service'][2] == \
        '/usr/lib/systemd/system/orchard-pacman-init.service'
    # What the kernel package needs at install: it has no depends, and its hooks run orchard's
    # boot-entries (POSIX sh), which calls these.
    for name in BOOT_ENTRIES_COMMANDS:
        assert 'usr/bin/' + name in entries, name
    # The buttons (Power: lock and screen off; Power or Home: screen on; volume) are orchard's
    # platform service: the kernel package brings orchard-buttons and its generator enables it
    # on every boot. The root has no copy of its own, never masks it, and has loginctl for the lock.
    assert not [name for name in entries if 'orchard-buttons' in name], 'orchard-buttons belongs to the kernel package'
    assert 'usr/bin/loginctl' in entries
    # The console's touch keyboard is orchard's platform service too: no copy, no mask, no display manager.
    assert not [name for name in entries if 'orchard-keyboard' in name], 'orchard-keyboard belongs to the kernel package'
    assert WANTS + 'display-manager.service' not in entries
    # Every boot is reachable over USB: a serial console login, SSH and the USB network.
    assert entries[WANTS + 'getty.target.wants/serial-getty@ttyGS0.service'][2].endswith(
        'lib/systemd/system/serial-getty@.service')
    for unit in ('sshd.service', 'systemd-networkd.service', 'systemd-resolved.service', 'iwd.service',
                 'bluetooth.service'):
        assert enabled(entries, unit), unit
    assert not enabled(entries, 'systemd-networkd-wait-online.service')
    usb_network = entries['usr/lib/systemd/network/50-orchard-usb.network'][0]
    assert b'Name=usb0' in usb_network
    # Its one DHCP address is never held by a stored lease for a gadget MAC that is gone.
    assert b'\nPersistLeases=no\n' in usb_network
    assert b'ssh-keygen -A' in entries['usr/lib/systemd/system/sshd.service.d/orchard.conf'][0]
    assert b'PasswordAuthentication no' in entries['etc/ssh/sshd_config.d/orchard.conf'][0]
    assert any(line.startswith('Include /etc/ssh/sshd_config.d/') for line in
               entries['etc/ssh/sshd_config'][0].decode().splitlines()), 'sshd reads sshd_config.d'
    # ... and the internet over Wi-Fi on its own, or the kernel never updates: iwd configures the
    # network itself and gives its DNS to systemd-resolved, whose stub /etc/resolv.conf is.
    assert b'EnableNetworkConfiguration=true' in entries['etc/iwd/main.conf'][0]
    assert b'NameResolvingService=systemd' in entries['etc/iwd/main.conf'][0]
    assert entries['etc/resolv.conf'][2] == '../run/systemd/resolve/stub-resolv.conf'
    for unit in ('orchard-platform.service', 'orchard-splash.service', 'orchard-ready.service'):
        assert entries[WANTS + 'multi-user.target.wants/' + unit][2] == '/usr/lib/systemd/system/' + unit
    # resize2fs, fsck.vfat, chpasswd and python3: what the install finish step runs in the root.
    for name in ('usr/bin/resize2fs', 'usr/bin/fsck.vfat', 'usr/bin/chpasswd', 'usr/bin/python3', 'usr/bin/sshd',
                 'usr/bin/iwctl', 'usr/lib/iwd/iwd', 'usr/bin/sudo',
                 'usr/lib/bluetooth/bluetoothd', 'usr/bin/bluetoothctl',
                 'usr/libexec/orchard-ready', 'usr/libexec/orchard-check-platform',
                 'usr/libexec/orchard-clear-splash', 'usr/libexec/orchard-console'):
        assert name in entries, name
    for name in ('usr/libexec/orchard-ready', 'usr/libexec/orchard-check-platform'):
        assert entries[name][1] & 0o111, name
    # Root is locked; the one user gets its password at install, and sudo through wheel.
    shadow = entries['etc/shadow'][0].decode().splitlines()
    assert any(row.startswith(('root:*:', 'root:!')) for row in shadow)
    assert any(row.startswith(('tablet:!:', 'tablet:*:', 'tablet:!*:')) for row in shadow)
    assert entries['etc/shadow'][1] & 0o007 == 0
    assert entries['etc/machine-id'][0] == b''
    groups = {row.split(':')[0]: row.split(':')[3].split(',') for row in entries['etc/group'][0].decode().splitlines()}
    assert 'tablet' in groups['wheel']
    sudoers = entries['etc/sudoers.d/10-orchard-wheel']
    assert b'\n%wheel ALL=(ALL:ALL) ALL\n' in sudoers[0] and sudoers[1] & 0o777 == 0o440
    # The boot splash m1n1 paints when the system starts (orchard docs/boot-contract.md, Splash):
    # OSPL, width and height, then XRGB8888 pixels.
    splash = entries['usr/share/orchard/splash'][0]
    width, height = struct.unpack_from('<II', splash, 4)
    assert splash[:4] == b'OSPL' and 0 < width <= 2048 and 0 < height <= 2048
    assert len(splash) == 12 + width * height * 4, 'the boot splash'
    assert json.loads(entries['etc/orchard/release.json'][0])['release'] == record['release']
    users = [line.split(':') for line in entries['etc/passwd'][0].decode().splitlines()]
    assert [row[0] for row in users if 1000 <= int(row[2]) < 60000] == ['tablet']
    return {'system': 'archlinuxarm', 'architecture': arch, 'pacman_architecture': target['pacman'],
            'elf_files': elf_files, 'packages': len(packages),
            'root_sha256': record['sha256'], 'root_bytes': record['bytes'],
            'expanded_bytes': size, 'root_members': len(entries), 'splash': [width, height],
            'init': 'systemd', 'libc': 'glibc', 'compression': 'gzip',
            'physical_device_operations_performed': False, 'hardware_validated': False}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--orchard', type=Path, help='orchard snapshot (default: ORCHARD_CHECKOUT, then .orchard)')
    args = parser.parse_args()
    HARDWARE = orchard_root(args.orchard)
    result = audit(args.directory)
    (args.directory / 'audit.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))
