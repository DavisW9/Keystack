# Keystack

**Keystack is a keyboard-first Codex client for the M5Stack CardputerZero.**

Keystack brings Codex sessions to the CardputerZero's small screen and keyboard.
Start conversations in a project on the device, or connect to a paired computer
over SSH and work in a project there. The app supports streaming responses,
session history, turn interruption, and approval prompts, with a QR code for
device sign-in. Sessions and project files stay on the machine running Codex.

**Beta:** Keystack is under active development and is not yet a final release.
Some workflows, including a complete on-device coding task and remote pairing on
real hardware, still need end-to-end verification. The beta has been approved
for distribution through the CardputerZero App Store.

## Installation

Install Keystack from the [CardputerZero Store](https://cardputer.cc/#/apps/KEYS),
or find it in the Store on your device using share code **`KEYS`**. The current
Store release is `0.0.5-beta1` (package `codex-cardputer`).

## Using the app

Select **Keystack** from the device launcher. Use F / X (up/down) to select an
item, Enter to open it, and Esc to return home. Hold Esc to exit the app. F and
X type normally in text fields.

- **New Chat** opens a session in the selected project folder. Enter a prompt
  and press Enter; replies stream into the response view. Press Enter after a
  completed response to reply, or use F / X to scroll.
- **History** lists sessions created by this app on the current execution host.
- **Settings** selects the project, signs in, installs Codex if necessary,
  pairs a computer, switches back to the device, or interrupts a running turn.
- Approval requests show the available request details. Y approves once and N
  denies. File changes without a reviewable diff and requests too large for the
  display can only be denied. Other server requests are rejected explicitly.

For local use, choose **Settings → Sign in**, scan the displayed QR code, and
enter the displayed device code in the browser. When Codex is missing, **Settings → Install Codex** downloads
the official ARM64 release and verifies its SHA-256 digest before installing it
under `~/.local/share/codex-cardputer/`. The device's `/tmp` is only 32 MiB;
the installer uses the home filesystem instead.

## Pairing a computer

The computer must have an SSH server and Codex CLI installed. Its account must
already be signed in to Codex. On the Cardputer choose **Settings → Pair
computer**, enter `user@hostname`, and compare the displayed Ed25519 fingerprint
with the computer's SSH host fingerprint. On macOS, the latter can be viewed
with `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub -E sha256`. Confirm only
if they match.

The app displays the Cardputer's public key, also available on the Cardputer at
`~/.local/share/codex-cardputer/ssh/id_ed25519.pub`. Add that public key to the
computer account's `~/.ssh/authorized_keys` through a trusted channel. Press C
in the pairing screen to connect. SSH uses the app's dedicated key and pinned
host keys; OpenAI credentials stay on the host running Codex. Session records
are separated by host.

**Settings → Revoke pairing** removes the pinned host key from the Cardputer.
Also remove the device's public key from the computer's `authorized_keys` to
revoke access there. A changed host key must be verified again before pairing.

## Build and test

Python 3.9+, CMake 3.31+, Ninja, an AArch64 cross compiler, and the CardputerZero
SDK are required for the device build. The official preset downloads the SDK
and LVGL on first use.

```sh
python3 -m unittest discover -s tests -v
cd device
cmake --preset cp0-cross
cmake --build --preset cp0-cross-rel --parallel 4
cd ..
python3 tools/package_cp0.py --maintainer 'Your Name <you@example.com>'
```

The package is written to `device/dist/`. The packaging helper accepts a maintainer for
local builds; public distribution requires real maintainer and store metadata,
device screenshots, and the CardputerZero review process.

For a Mac simulator build, configure `device/` with `cmake --preset
darwin-arm64`, then build with `cmake --build --preset darwin-arm64-dbg` from
that directory. `CARDPUTER_PREVIEW=home`, `compose`, `response`, or `login` renders a
non-networked preview and exits; `CARDPUTER_SCREENSHOT_DIR` controls where the
preview screenshot is written.

The official Codex binary is not bundled. This project is an independent
client; account access, usage limits, and Codex settings are managed by the
user's Codex installation.

## License

Keystack is available under the [MIT License](LICENSE). The CardputerZero
template retains its original [license notice](device/LICENSE); bundled fonts
have their own [license notice](device/assets/fonts/LICENSE.txt).
