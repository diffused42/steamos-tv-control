# Third-party parts in the AppImage

| Part | Licence | Source |
|---|---|---|
| Qt 6 and PySide6 | LGPL-3.0 | https://code.qt.io and https://pypi.org/project/PySide6-Essentials/ |
| Python | PSF-2.0 | https://www.python.org |
| jeepney | MIT | https://gitlab.com/takluyver/jeepney |
| certifi | MPL-2.0 | https://github.com/certifi/python-certifi |
| PyInstaller bootloader | GPL-2.0 with an exception allowing any app | https://pyinstaller.org |
| AppImage runtime | MIT | https://github.com/AppImage/type2-runtime |
| X11 helper libraries (xcb, xkbcommon) | MIT | Debian packages |

Qt is used unmodified and as separate library files. To swap in your own build, run the AppImage with
`--appimage-extract`, replace the files under `usr/app/_internal/PySide6`, and start `AppRun`.

The table of video modes in `vic.py` was generated from the mode list in the Linux kernel's
`drm_edid.c` (MIT licence).
