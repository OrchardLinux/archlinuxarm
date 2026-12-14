# Notes for coding agents

## Read orchard's AGENTS.md first

Every agent working in any OrchardLinux repository reads OrchardLinux/orchard's
AGENTS.md before it starts, every session, whatever the task:
https://github.com/OrchardLinux/orchard/blob/main/AGENTS.md
(raw: https://raw.githubusercontent.com/OrchardLinux/orchard/main/AGENTS.md).
Fetch it even without a local orchard checkout. Its rules apply here too,
above all: every build goes through `orchard build`, never a producer or a
build script run by hand. Where this file says more, both apply.

In short: clean up what you made when you are done with it, check `df -h ~`
before large builds, don't delete what others made unless asked, and ring the DFU bell
when a person has to do something physical.

This repository is Arch Linux ARM for Orchard, and an example people copy to start
their own distribution: keep it small and readable, Arch Linux ARM's packages as
they are, with only what Orchard needs added, for aarch64 and armv7h alike. Its build runs orchard's producers as
commands and imports none of orchard's Python (`snapshot.py`,
`tests/test_no_orchard_imports.py`).
