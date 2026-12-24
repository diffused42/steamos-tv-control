# Test report: 0.1.0rc1

## In one line

The software passes its tests in simulation. **Nothing has been tested on a real SteamOS PC, adapter, TV or controller.**

## Tested on real hardware

Nothing yet. The [hardware checklist](HARDWARE_CHECKLIST.md) is for the owner to fill in.

## Tested with stand-ins

| What | How |
|---|---|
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

- SteamOS itself, including Game Mode, its password window, and its own CEC service and settings
- Whether the UGREEN DP134 passes CEC, and how the Samsung UN65TU7000 behaves
- Waking the PC with the controller
- Whether SteamOS updates keep the wake rule
- Whether Steam's power menu announces shutdown and restart in the way the service expects
- An update from one published version to another, since this is the first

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
