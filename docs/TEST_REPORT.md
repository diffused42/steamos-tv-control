# Test report: 0.1.0

## In one line

0.1.0rc2 fixed the two faults found in 0.1.0rc1, and the owner reported that it works on the real PC and TV. 0.1.0 changes only the
version number and documents.

## Tested on real hardware

Reported by the owner on 24 December 2026, with 0.1.0rc1, a UGREEN DisplayPort to HDMI adapter and a Samsung TV:

| Test | Result |
|---|---|
| TV off and on by direct command | Worked, so the adapter passes CEC |
| Switch the TV to the PC | Worked |
| TV off when the PC sleeps | Failed after the input test. Worked after a restart without that test |
| TV on when the PC wakes | Failed |

With 0.1.0rc2, later the same day, the owner reported "Works perfect now" and then approved it as stable. The results of the
individual [checklist](HARDWARE_CHECKLIST.md) items were not reported, so these are not confirmed here: ten cycles in a row, a sleep
of over an hour, restart, shutdown, revert, and a SteamOS update.

**Cause of the first fault** (matches the test above and `cecd`'s source): `cecd` learns which input is showing only from the TV's
messages, so it missed the app's own switch and left the TV on.

**Likely cause of the second** (supported by the fix working, but not measured on this PC): the adapter loses its CEC state in sleep while Linux believes it is still set.
A kernel report describes this with a UGREEN adapter, a Radeon RX 9070 XT and a Samsung TV:
https://ratatoskr.run/dri-devel/2026/09/17532352/t


## Tested with stand-ins

| What | How |
|---|---|
| An adapter that stops passing CEC in sleep, and an input switch that SteamOS misses | Simulated, and through the real service on a private D-Bus. The earlier code fails these tests |
| Missing device, silent TV, invalid address after resume, slow adapter, permission denied | Simulated TV and adapter |
| TV off before sleep, retries after resume, 10 sleep and wake cycles, shutdown, restart, sleeping again during a retry, a hung SteamOS service | The real service process on a private D-Bus, with stand-ins for logind, `cecd` and SteamOS Manager |
| SteamOS's setting resetting itself (issue 2916) | Stand-in that behaves as the issue describes |
| Interrupted update, short download, bad or missing checksum, new version that will not start or crashes, revert, damaged version files | Real files in a temporary folder, with a stand-in for GitHub |
| Install, repair, uninstall restoring the earlier state, declined password | Temporary folders and a pretend `/sys` and `/etc` |
| The script that runs as root | The exact script, limited to a temporary folder. Never run through `pkexec` |

## Tested for real

| What | How |
|---|---|
| The built AppImage starts, and its window works by keyboard from checks to install | Clean Arch Linux container, normal user, simulated TV |
| The packaged service, and fallback from a damaged or crashing version | The AppImage itself on Ubuntu |
| Kernel CEC structures and command numbers | Compared with the Linux header by compiling it |
| Linting, strict types, ShellCheck | Every push |

## Not tested

- Game Mode and the password window on SteamOS
- The checklist items listed above as not confirmed
- Whether SteamOS updates keep the wake rule
- Whether Steam's power menu announces shutdown and restart in the way the service expects
- An update from one published version to another

## Review pass

Done after the code was written, by re-reading it against the brief. The same author did it, so it is not an independent
audit. Found and fixed, each with a test unless noted:

- A sleep lock could leak, delaying every later sleep by five seconds
- A failed install could leave a half-made record
- A hung SteamOS service could use up the time allowed before sleep
- Other projects' user services were not detected
- The input switch could be sent before the TV was ready
- "Yes" was preselected in the TV test, so a stray press could record a pass (fixed, checked by the window test)
- Setting a missing password was not explained before the step that needs it
