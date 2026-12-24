# Design, test plan and assumptions

Written before the code. Research date: 24 December 2026.

## What SteamOS already does

Read from the source of Valve's CEC daemon, `cecd` 0.3.0 (GitHub mirror `OpenGamingCollective/linux-cec`,
commit `6dfd14b`), an older `steamos-manager` mirror, and SteamOS issues 2553, 2626, 2906, 2916 and 2951.

| Event | Native behaviour | Gap |
|---|---|---|
| Sleep | `cecd` holds a logind delay lock. It sends Standby if `suspend_tv` is on and the PC is the active source. | The setting can silently reset to off (#2916). |
| Resume | Sends Image View On, then Active Source twice, one second apart. Then gives up. | A slow TV or adapter can miss it (#2553). |
| Shutdown | Nothing. `cecd` listens only for sleep. | TV stays on. |
| Reboot | Nothing. | None. This is what we want. |
| Controller wake | SteamOS ships a udev rule for the 2026 Steam Controller (`28de:1302`), its puck (`1304`) and the Steam Machine's built-in one (`1305`). | Older versions lack it. |

## Approach

1. **Every TV command goes through `cecd`.** The app never writes to `/dev/cec*`, so there is one sender on the
   bus. If `cecd` is missing, the app says to update SteamOS and does not install.
2. **One owner per event.** On sleep, if the native `SuspendTv` is on, the app sends nothing. If it is off, the app
   sends Standby under its own delay lock. The choice is made from the live setting each time, so both never send.
3. **On resume the app backs up `cecd`.** It waits for a valid physical and logical address, gives the native wake
   time to work, asks the TV for its power state, and retries at most three times. Once the TV reports that it is on, the app
   selects the PC's input once and stops, so it cannot fight someone who changes input later.
   If nothing answers after sleep, it asks `cecd` to reload. `cecd` then drops and reclaims its CEC address, which makes the
   kernel switch CEC off and on in the adapter (`cec_adap_enable` in `cec-adap.c`). A later try restarts `cecd`. The same
   reload is used after an input switch that `cecd` did not notice.
4. **On shutdown the app sends Standby** only for a power-off, only if `cecd` says the PC is the active source.
   Reboot, or a shutdown whose type is unknown, leaves the TV alone.
5. **The background service is a systemd *user* service** in the home folder. It needs no admin rights, and SteamOS
   updates do not replace the home folder.
6. **Admin rights are used for one thing:** a udev rule that lets the controller wake the PC, and only if SteamOS has not
   already enabled it. The rule is listed in `/etc/atomic-update.conf.d/` so that updates keep it.
   No file the user can write is ever run as root: the fixed script text is passed to `/bin/sh` through `pkexec`.

The kernel source (`drivers/usb/core/hub.c`, `hcd-pci.c`) shows that a hub's own `power/wakeup` does not need to be on for a
device behind it to wake the PC. The device and its PCI USB controller do. The app reports hubs but does not change
them, because hub wake would also wake the PC when anything is plugged in.

## Parts

| Part | Job |
|---|---|
| `checks` | Read-only diagnosis |
| `livetest`, `verdict` | Guided test and result |
| `engine`, `agent` | Sleep, resume and shutdown behaviour; the background service |
| `installer`, `rootsteps` | Show, apply, repair and undo changes |
| `versions`, `updater`, `launcher.sh` | Three stored versions, verified updates, revert, automatic fallback |
| `ui` | The window |
| `sim` | Simulated TV, adapter and SteamOS for tests |

## Updates

A download goes to a staging folder. It is checked against the release's SHA-256, then started once in self-check mode, then
moved into place with an atomic rename. Only then does a one-line `current` file change. A new version stays "pending" until its window
has opened. If it fails before that, the launcher returns to the last good version and that version's settings and service.

Releases carry a GitHub build attestation (Sigstore). It needs no signing key, so there is none to leak. The app itself
checks SHA-256 over HTTPS. That detects a damaged download, but not a compromised GitHub account.
`gh attestation verify` checks where a file was built.

## Test plan

| Level | Covers |
|---|---|
| Unit | EDID and address parsing, checks against fake `/sys` trees, verdicts, redaction, version store |
| Simulated CEC | Missing device, silent TV, invalid address after resume, slow adapter, permission denied, TV on another input, reset native setting |
| Integration | The real agent process on a private D-Bus with stand-ins for logind, `cecd` and SteamOS Manager |
| Updates | Interrupted download, bad checksum, broken new version, rollback, uninstall |
| Shell | ShellCheck; the root script run against a temporary directory |
| Packaged app | The built AppImage in a clean Arch Linux container, with the window driven by keyboard |
| Hardware | The owner's checklist. Nothing else counts as hardware proof. |

## Assumptions and things not verified

- **The UGREEN DP134 passes CEC.** Confirmed by the owner's test on 24 December 2026, while the PC is awake.
- **A reload restores CEC after sleep.** Expected from the kernel and `cecd` source. The owner reported on 24 December 2026 that the version using it works.
- **The Samsung UN65TU7000 answers power-status requests.** Unknown. If it does not, wake still retries, but is reported as unconfirmed.
- **The mirror matches what SteamOS ships.** Version numbers agree (0.3.0), but Valve's own GitLab could not be reached from the build environment.
- **`HdmiCec2` on SteamOS Manager.** Property names come from issue 2626, not from source. The app falls back to `HdmiCec1`.
- **Steam's power menu goes through logind.** Expected, since `cecd` relies on it for sleep. Shutdown is not confirmed.
- **The keep-list format** (one path per line) is taken from working community projects.
- **Which input the TV shows** comes from `cecd`. It assumes the PC is showing until another device says otherwise, so a TV
  that is playing its own app may be turned off with the PC.
- **Issue 2906:** on some boards the 2026 Steam Controller wakes the PC from deep sleep and then turns off. This app cannot fix that.

## Other projects

- `Twsts/steamos-cec-toolkit` is MIT licensed. Studied for behaviour and D-Bus names. No code copied.
- `ndgh62m8hj-boop/steamos-cec-bt-wake` has no licence file, so no code was used. Its published behaviour (reboot leaves the
  TV alone, shutdown only if showing the PC) informed the requirements.
- If either project's services are installed, the app reports a conflict and will not install beside them.
