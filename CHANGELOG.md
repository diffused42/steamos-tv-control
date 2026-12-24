# Changelog

## 0.1.0

First stable version. Same behaviour as 0.1.0rc2, which the owner reported working on a real SteamOS PC and Samsung TV.

## 0.1.0rc2

Fixes two faults found in the first test on a real PC and TV.

- The TV stayed on at sleep if the app had switched its input earlier. SteamOS had not noticed the switch.
- The TV did not turn back on after sleep. Some DisplayPort adapters appear to stop passing CEC during sleep, so the app
  now resets the adapter through SteamOS's own service and tries again. This fix still needs testing on a real PC.
- Reports now include a step-by-step log of what happened after waking.

## 0.1.0rc1

First test version.

- Checks the PC, adapter, TV and controller without changing anything.
- Guided TV test, a clear result for each TV, and a report you can save.
- Install, repair and uninstall, with every change listed first.
- Backs up SteamOS's own TV control after sleep, and adds TV off at shutdown.
- Updates with a checksum check, revert to any of the last three versions, and automatic fallback.
