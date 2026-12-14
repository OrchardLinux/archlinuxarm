# Arch Linux ARM

Arch Linux ARM with Orchard's kernel. Not an official Arch Linux ARM release.

This is Arch Linux ARM for Apple devices, built on
[Orchard](https://github.com/OrchardLinux/orchard). It is Arch Linux ARM's own packages from
its own signed mirrors, installed with pacman, not a fork. This is its Base edition: a
headless system, with only what Orchard needs added. It runs on Orchard's 64-bit boards
(aarch64) and its 32-bit ones (armv7h), one release for both. It is also an example: a whole
Orchard distribution in one small repository, there to be read and copied.

## What Orchard adds to plain Arch Linux ARM

- **The kernel, as a pacman package.** The root has no kernel, initramfs or firmware.
  The installer installs Orchard's `linux-orchard-PLATFORM` package with `pacman -U`
  (release.toml `base = "pacman"`). Its pacman hooks run orchard's `boot-entries`, which
  writes the boot entry. The package has no depends, so the audit checks that the root has
  every command that script calls.
- **Orchard's package repository.** `/etc/pacman.conf` lists `[orchard]` before Arch Linux
  ARM's own repositories, so `pacman -Syu` keeps the kernel updated like any other package.
  It is signed: pacman.conf lists its signed copy (`orchard-$arch`) with
  `SigLevel = Required DatabaseOptional`, and the root has `orchard-keyring`, the package
  with the repository's key, as Omarchy A does. Each device makes its own pacman keyring on
  its first boot (`orchard-pacman-init`), with Arch Linux ARM's keys and Orchard's; the root
  ships none.
- **Wi-Fi.** iwd configures the network itself (address, routes) and hands its DNS servers
  to systemd-resolved, so the system reaches the internet on its own and gets its updates.
  The Wi-Fi firmware comes with the kernel package.
- **USB serial and USB network on every boot.** There is a login on the USB serial
  console (`serial-getty@ttyGS0`). Arch's OpenSSH is set to keys only, and makes its host
  keys on first boot. systemd-networkd brings up `usb0` at 172.16.42.1 and hands out .2 by
  DHCP.
- **A mark on the screen.** The device shows a plain hexagon while the system installs (the
  64-bit release's `logo`) and every time it starts (the boot splash,
  `/usr/share/orchard/splash`, which m1n1 paints), until the console takes over
  ([boot/](boot/README.md)). It is not the Arch Linux logo: that is a trademark this
  unofficial release has no permission for.
- **Four small services** (`overlay/`):
  - a hardware check (`orchard-platform`);
  - clearing the boot splash and starting the tty1 console (`orchard-splash`);
  - the device's own pacman keyring (`orchard-pacman-init`);
  - `orchard-ready`, which writes `/run/orchard-ready` once SSH, the USB network and
    the serial console are up. The installer waits for that file.

The one user is `tablet`, in `wheel`, which may use `sudo`; the installer sets its password.
Root is locked. The system installs to `/archlinuxarm` by default, beside other systems.
Everything else (the kernel, device trees, boot chain, install tools and board data) comes
from the Orchard build the user chooses, not from this repository.

## Connect to Wi-Fi

Log in over USB (serial or `ssh tablet@172.16.42.1`), then:

```sh
iwctl station wlan0 scan
iwctl station wlan0 get-networks
iwctl station wlan0 connect NAME     # asks for the passphrase; iwd remembers the network
sudo pacman -Syu                     # Arch Linux ARM's updates and Orchard's kernel
```

## Keyboards

- **Touch keyboard**: on the console from boot, at the bottom of the screen; the console
  shrinks to fit above it and it turns with the screen. Its own hide key (the keyboard symbol at the end of
  its bottom row) leaves a small tab at the bottom edge; tap the tab to bring it back. The same
  on every device, no hardware button (`sudo orchard-keyboard` does the same from a shell). It is
  Orchard's ([docs/keyboards.md](https://github.com/OrchardLinux/orchard/blob/main/docs/keyboards.md)),
  postmarketOS's buffyboard, and comes with the kernel package. It stays away from a desktop:
  where a display manager is enabled it does not start.
- **Bluetooth keyboard**: `sudo orchard-pair` scans, lists the keyboards found, pairs the one
  you pick (type the code it shows on the keyboard, then Enter) and trusts it, so it connects
  again on every boot. Arch Linux ARM's BlueZ starts once the kernel finds a controller;
  `bluetoothctl` is there for anything else. Which boards' Bluetooth works: Orchard's device
  data, which the installer shows.
- **USB keyboard**: through Apple's Lightning to USB Camera Adapter (or a USB-C adapter), on
  boards whose USB host works. A plain USB-C-to-Lightning cable cannot power one.

## Build it

Put orchard's launcher on your PATH once (see its
[README](https://github.com/OrchardLinux/orchard#develop)), then, in this checkout:

```sh
orchard build        # the base and artwork if they changed, then a release in out/releases/dev-DATE-TIME, audited
orchard build --platform apple-armv7   # the 32-bit root instead
orchard install      # install the last build
ORCHARD_REF=main bash ci/dependencies   # once: orchard's producers and the test tools in .venv/
.venv/bin/python -m unittest discover -s tests
```

The base needs an ARM64 Podman environment (macOS: `podman machine` on Apple silicon). The
32-bit base runs Arch Linux ARM's armv7h packages' scripts, so it needs a CPU that runs 32-bit
ARM code, or qemu-arm registered with binfmt_misc; Apple's chips run none, so on a Mac it is
built in CI. `orchard build --explain` prints what a build ran. A build checks the release,
but that is not a test on hardware.

## How it is made

| Path | What it is |
| --- | --- |
| `orchard.toml` | makes this checkout an Orchard distribution: its name (`archlinuxarm`, the distro its releases record), its build entry, and the parts of orchard it takes (none) |
| `tools/build.py` | the entry `orchard build` runs: the base when its files changed, then the release and its audit |
| `boot/` | the boot artwork: the mark as the boot splash and the install logo |
| `base/` | `Containerfile` (the digest-pinned aarch64 image), `armv7/` (the pinned, signed armv7h root archive) and `install-base` (the pacman recipe run in either) |
| `build_base.py` | builds the base: in a Podman container locally, natively as root in a chroot in CI |
| `overlay/` | the files added to Arch Linux ARM: systemd units, sshd's keys-only settings, iwd's settings, sudo for wheel, the USB network, the helpers |
| `build.py` | assembles the release: the root, its block image, `release.toml` and the index |
| `audit.py` | checks the release it built |
| `snapshot.py` | finds the orchard snapshot and runs its producers as commands |
| `ci/dependencies` | the orchard that CI uses (its producers) |
| `ci/qemu-arm` | lets an ARM64 Linux host without 32-bit ARM code run the armv7h base's programs (CI) |
| `tests/` | the tests, run against orchard `main` |

The build imports none of orchard's Python. It runs orchard's producers as commands
from an orchard snapshot (orchard's
[distribution contract](https://github.com/OrchardLinux/orchard/blob/main/docs/distribution-contract.md)).
`orchard build` passes its own snapshot; this is what `tools/build.py` runs with it:

```sh
python3 build_base.py --arch aarch64 --output out/base/base.tar.gz
python3 boot/build-artwork.py --output out/artwork
python3 build.py --arch aarch64 --base out/base/base.tar.gz --base-receipt out/base/base.tar.gz.json \
  --artwork out/artwork --orchard "$ORCHARD" --version VERSION --output out/releases/VERSION
python3 audit.py out/releases/VERSION --orchard "$ORCHARD"
```

1. **Base.** `build_base.py` runs `base/install-base` in the pinned Arch Linux ARM
   environment: for aarch64 the image Omarchy A builds in, for armv7h Arch Linux ARM's
   official root archive of one dated build, checked against its size, sha256 and Arch Linux
   ARM's build signing key. The recipe ranks the mirrors, sets up the keyring and installs
   `base` and the few packages the system needs into `/archroot` with `pacman --root`, which
   mounts nothing. It lists `[orchard]` in the root's `pacman.conf`, adds the user `tablet`
   and enables the services. The result has no kernel, no SSH host keys, no pacman keyring
   and an empty machine ID. Package versions are recorded in
   `/etc/archlinuxarm-packages.lock`. The base is kept in `out/components/` and rebuilt
   only when its files change.
2. **Artwork.** `boot/build-artwork.py` renders the mark (`boot/artwork/`) into the boot
   splash and m1n1's logo. It needs `rsvg-convert`, and is kept in `out/components/` like
   the base.
3. **Release.** `build.py` puts the base, `overlay/` and the splash into one root archive. It
   makes that archive the block image the installer writes (`orchard.image.root_image`), then
   writes `release.toml` and the `index.toml` that pins it. `release.toml` holds the root,
   `base = "pacman"`, `default_root = "/archlinuxarm"`, the account and, on 64-bit, the logo
   (`logo.bin`, beside it).
4. **Audit.** `audit.py` reads the root without extracting it on the host. It checks what
   every boot and the install need: systemd, the USB serial console, SSH, the USB network,
   Wi-Fi with iwd and its DNS, Orchard's repository first in `pacman.conf`, the one user in
   `wheel` with sudo, the splash and the logo, every program of the root's architecture, no
   kernel, firmware or regulatory database, and no private state.

## Start your own distribution

Click **Use this template** on GitHub, or copy this repository. Give `orchard.toml` a
new `name`, then change `base/install-base` and `overlay/`. Keep what every Orchard
system needs, which the audit checks:
- the kernel package's way in (here `pacman` and the commands of `boot-entries`);
- Orchard's package repository;
- a login on the USB serial console, SSH, and the USB network;
- a way onto the internet (here iwd), or the kernel never updates;
- the ready file the installer waits for.

Orchard's [distribution contract](https://github.com/OrchardLinux/orchard/blob/main/docs/distribution-contract.md)
says what a release must contain. The other standard distributions are
[Debian](https://github.com/OrchardLinux/debian),
[Minimal Alpine](https://github.com/OrchardLinux/alpine) and
[Omarchy A](https://github.com/OrchardLinux/omarchy-a).

## Releases

`.github/workflows/tests.yml` runs the tests on pull requests and `main`.
`.github/workflows/release.yml` builds a release for every tag `vX.Y.Z` and for manual
dispatches:
- both bases are built natively on Linux ARM64 (`skopeo`/`umoci` or the pinned archive, and
  a chroot: the same recipe as locally), armv7h's under qemu-arm where the runner's CPU runs
  no 32-bit code;
- then both roots are built and audited, and published as one release with
  `orchard.image.publish`: its `index.toml` pins the aarch64 root under `[release]` and the
  armv7 root under `[releases.armv7]`;
- every asset is attested, and the attestation bundle `archlinuxarm-build.sigstore.jsonl`
  is kept beside the assets;
- a tag publishes the release "Arch Linux ARM X.Y.Z" as the latest; a manual dispatch
  builds and audits both roots and publishes nothing.

Publishing needs an orchard whose `orchard.image.publish` takes `--distro archlinuxarm`.

## License

See [LICENSE](LICENSE) and [NOTICE](NOTICE). Arch Linux is a trademark of the Arch Linux
project; this is not an official Arch Linux or Arch Linux ARM release, and no endorsement is
implied. The boot artwork is this repository's own mark, not the Arch Linux logo.
