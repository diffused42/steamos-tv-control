# Hardware checklist

Only the owner's PC and TV can prove these. A version is marked stable after every line passes.
Save a report from the app if anything fails.

## Before you start

- [ ] Anynet+ on, USB wake on in the BIOS, ErP off, puck in the PC itself
- [ ] All checks run. CEC adapter: Pass or Fail? (This settles the UGREEN question.)
- [ ] TV test finished, result noted
- [ ] Installed. **Set up** says everything is in place

## Sleep and wake, 10 times

Sleep from the controller, wait 30 seconds, wake with the controller.

| Cycle | TV off | Controller woke PC | TV on | Showed PC |
|---|---|---|---|---|
| 1 | | | | |
| 2 | | | | |
| 3 | | | | |
| 4 | | | | |
| 5 | | | | |
| 6 | | | | |
| 7 | | | | |
| 8 | | | | |
| 9 (sleep for over an hour) | | | | |
| 10 (TV on another input before sleep: it should stay on) | should stay on | | | |

## The rest

- [ ] Restart: the TV stays on
- [ ] Shut down while the TV shows the PC: the TV turns off
- [ ] Shut down while the TV shows something else: the TV stays on
- [ ] Update to the next test version, then one more sleep and wake
- [ ] Turn off the network, revert to the earlier version, then one more sleep and wake
- [ ] After the next SteamOS update: **Set up** still says everything is in place, or Repair fixes it
