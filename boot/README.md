# Boot artwork

The device shows a plain mark, a hexagon in light grey on black: on 64-bit boards while the
system installs, and on every board every time it starts. Orchard supplies the kernel, the boot
chain and m1n1; this directory supplies only the picture, as data for orchard's m1n1.

## Artwork

`artwork/mark.svg` is this repository's own drawing, under its license (`artwork/source.json`).
It is not the Arch Linux or Arch Linux ARM logo. The Arch Linux logo is a trademark, and its
[trademark policy](https://terms.archlinux.org/docs/trademark-policy/) asks for the Arch Linux
Project Lead's explicit permission for a product with a new kernel; Arch Linux ARM uses it under
such permission. This unofficial release has none, so it shows a mark of its own. A
distribution started from this repository puts its own picture here.

## What is made from it

`build-artwork.py --output DIR` makes two files, the mark centred on black:

- `DIR/splash`: orchard's boot splash (orchard `docs/boot-contract.md`, Splash), at the
  size in `artwork/presentation.json` (400 pixels). The root carries it as
  `/usr/share/orchard/splash`; orchard's `boot-entries` copies it beside each boot entry,
  and m1n1 paints it when the entry starts, before the kernel.
- `DIR/logo.bin`: m1n1's custom logo (`m1n1_logo_256128`: RGBA on black, 256×256 then
  128×128). `build.py` puts it in the 64-bit release as its `logo`; the installer hands it to
  orchard's m1n1, which shows it while the system installs. The 32-bit boards start without
  m1n1's install screen, so their release has no logo.

`generate-logo.py` renders the mark with `rsvg-convert` (the only tool it needs) and
flattens it on black; `splash.py` writes the splash format. `tools/build.py` (the
`orchard build` entry) builds the artwork as a component kept in `out/components/artwork/`,
rebuilt only when these files change.

## Clearing the splash

The splash stays until the system draws over it. `orchard-splash.service` runs
`orchard-clear-splash` (black, within the framebuffer it finds) and then
`orchard-console` on tty1, once the system is up.
