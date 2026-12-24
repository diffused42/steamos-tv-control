# SteamOS TV Control

Turns your TV on and off with your SteamOS PC, over the HDMI cable (HDMI-CEC).

- Wake the PC with the Steam Controller: the TV turns on and shows the PC.
- Put the PC to sleep or shut it down: the TV turns off, if it is showing the PC.
- Restart the PC: the TV is left alone.

It first checks whether your PC, adapter and TV can do this, and tells you plainly if they cannot.

> Works on one real setup so far: a SteamOS PC with an AMD graphics card, a UGREEN DisplayPort to HDMI adapter and a Samsung TV.
> Yours may differ, so run the built-in test.
> See the [test report](docs/TEST_REPORT.md).

## What you need

- A PC running SteamOS 3.8 or newer. The app works through SteamOS's own TV control service.
- A TV with HDMI-CEC. Samsung calls it **Anynet+**.
- A connection that carries CEC. Many DisplayPort to HDMI adapters do not, whatever the listing says. The app tests yours.

## Install

1. In Steam, choose **Power > Switch to Desktop**.
2. Download `SteamOS-TV-Control-x86_64.AppImage` from [Releases](https://github.com/diffused42/steamos-tv-control/releases).
3. Right-click the file, choose **Properties > Permissions**, and tick **Is executable**.
4. Double-click it.
5. **Check**: turn the TV on, show the PC, and press **Run the checks**.
6. **Test the TV**: do the three steps and answer what you saw.
7. **Set up**: read the list of changes, then press **Install**.

If SteamOS does not already let your controller wake the PC, the app asks for your password once, to add that rule.
If you never set a password, open **Konsole**, type `passwd` and press Enter. The app never sees or stores it.

To open it in Game Mode, right-click it in the desktop menu and choose **Add to Steam**.

### Settings only you can change

- **TV:** turn on Anynet+ (HDMI-CEC).
- **BIOS:** turn on wake by USB, and turn ErP or EuP off.
- **Puck:** plug it into the PC itself, not a hub.

## Use

Nothing to do. A small background service runs from login. Open the app to change what the TV does, or to test a different TV:
connect it, run the checks again and repeat the test. Each TV model keeps its own result.

## Update

Open **Updates** and press **Check for updates**. Nothing is installed unless you agree. The download is checked first,
and if it is damaged or interrupted you keep the version you have.

## Revert

Open **Updates**, pick a stored version and press **Revert to this version**. The last three are kept. This works without internet and
brings back that version's settings and background service. If a new version cannot start, the app goes back by itself.

## Uninstall

Open **Set up** and press **Uninstall**. It shows what it will do, then puts back your earlier SteamOS settings and files.
Then delete the download.

## Troubleshooting

| Problem | Try this |
|---|---|
| No CEC adapter found | Turn the TV on, select the PC's input, and reseat the adapter in the graphics card. If it still fails, the adapter does not carry CEC. |
| The TV does not answer | Turn on Anynet+ (HDMI-CEC). Unplug the TV from power for a minute. |
| The TV stays on when the PC sleeps | Repeat the sleep test. If SteamOS's own command failed, **Set up** will offer the app's method. |
| The TV does not turn on after sleep | Some DisplayPort adapters stop passing CEC during sleep. The app tries to reset them. If it still fails, save a report right after waking. |
| The controller does not wake the PC | Check the BIOS settings above. Use the puck, not Bluetooth. |
| The controller wakes the PC, then turns off | A [known SteamOS problem](https://github.com/ValveSoftware/SteamOS/issues/2906) on some PCs. This app cannot fix it. |
| The TV turns on although you switched that off | A [known SteamOS problem](https://github.com/ValveSoftware/SteamOS/issues/2951). |
| "Needs repair" after a SteamOS update | Run the checks, open **Set up**, press **Repair**. |

Still stuck? Open **Result**, press **Save a report** and attach it to an [issue](https://github.com/diffused42/steamos-tv-control/issues).
The report leaves out names, serial numbers and network addresses.

## Checking a download yourself

```sh
sha256sum -c SHA256SUMS
gh attestation verify SteamOS-TV-Control-x86_64.AppImage --repo diffused42/steamos-tv-control
```

The second command proves that this repository's GitHub Actions built the file. The app itself checks only the SHA-256.

## For developers

[Design and assumptions](docs/DESIGN.md) · [Test report](docs/TEST_REPORT.md) · [Hardware checklist](docs/HARDWARE_CHECKLIST.md) · [Third-party parts](THIRD_PARTY.md)

```sh
pip install --require-hashes -r packaging/requirements-dev.txt
python -m pytest
PYTHONPATH=src python -m steamos_tv_control --simulate good
```

To release: set the version in `src/steamos_tv_control/__init__.py`, add a section to `CHANGELOG.md`, and merge to `main`. Then open
**Actions > CI > Run workflow** on `main`, or push a matching tag such as `v0.1.0`.
Nothing is published if any test fails.

MIT licence.
