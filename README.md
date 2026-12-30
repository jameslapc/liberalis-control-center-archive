# Liberalis Control Center

Liberalis Control Center is a desktop app that shows how a Suncomm O8 Ultra 5G router is doing and keeps working while the router is in IP passthrough.

This is still being tested and has no release yet. Changing router settings can drop your internet connection, so use it at your own risk.

Independent project, not affiliated with or endorsed by Suncomm or Quectel. Suncomm is a trademark of its owner.

Release notes are in [CHANGELOG.md](CHANGELOG.md).

## Supported platforms

- **Linux:** AppImage, the primary tested desktop.
- **Windows:** experimental until real-hardware testing is done.
- **macOS:** Apple Silicon / arm64 only, experimental until real-hardware testing is done.

## What it does

- **Overview:** signal strength, signal quality, bands in use, carrier aggregation and temperatures, with a plain summary at the top. Signal history charts and a tower / band drop log are on this page.
- **Live Aiming:** signal readings once a second, to help you find the best spot for the router.
- **Bands & Tower Lock:** see and change the bands the modem uses, scan nearby towers and lock to one tower. The SIM slot lock is on this page.
- **Network & 2.5G Port:** passthrough state, port roles, TTL, APN profiles, fan target and a latency check.
- **Connected Devices:** the devices the router can see.
- **VPN (WireGuard):** import a WireGuard file, preview the change, apply it, turn it off, or restore the previous settings.
- **Passthrough:** turn IP passthrough on or off with a safety check, and use **Keep Suncomm Reachable** on the same page: check whether the router is still reachable, generate the Asuswrt-Merlin script, or copy snippets for OpenWrt and pfSense / OPNsense, plus a direct LAN / USB fallback.
- **AT Console & SMS:** send standard modem AT commands through the router web API (`/wapi` `lte.at_cmd`) and read or delete text messages. The sanitized diagnostic export is on this page. The separate **Raw Snapshot JSON** export is not redacted and includes the IMEI.
- **Connection:** choose demo mode or connect to your router with the web password. SSH is not used.

The app talks to the Suncomm only through the HTTP `/wapi` JSON RPC. Firmware 9.9.8 does not start SSH by default. This app doesn't need it.

Five layouts are available: Classic, Merlin, GL.iNet, Signal Wall, and LuCI, a technical, minimal layout inspired by OpenWrt's LuCI. Dark and light mode are available.

The Connectivity Watchdog is *(preview only, not active)*.

## Supported hardware

Tested on one Suncomm O8 Ultra with a Quectel RM551E-GL on T-Mobile; other models may not work.

Not yet proven on a real router: turning passthrough on or off from this app, and a real VPN connection. Try those only when you can reach the router in person.

This version can no longer undo the backup-address change (Case B), so anyone who applied it with an older version should undo it with that older version BEFORE updating the router to 9.9.8.

## Safety notes

- **Lock the SIM before turning passthrough on.** If SIM selection is automatic, the router can hunt through empty slots and drop the connection. Before turning passthrough on, the app locks the SIM slot in use, reads the setting back, and stops if the lock did not stick or the slot in use is unknown.
- **Turning passthrough off restarts the router.** The 2.5G port also leaves the router's LAN, so a cable in that port must move to a 1G port. The app warns you before it does this.
- **Backups come first.** The old SIM settings are saved before any SIM change, and the previous VPN settings are saved before any VPN change, so you can go back.
- **Confirm before risky changes.** Changing bands, locking a tower, switching passthrough and rebooting ask you to confirm first. Smaller changes, such as **Unlock All Cells** and TTL, apply right away.
- **Private details are removed** from the sanitized diagnostic export and from reports and logs: passwords, IMEI, ICCID, phone numbers, cell IDs, MAC addresses and public IP addresses. Check the export before you post it: a phone number written as plain digits, or a MAC address without separators, is not caught. The **Raw Snapshot JSON** export is not redacted and includes the IMEI. Your router password is saved only on your own computer.
- The app never flashes firmware.

## Download and install

There are no downloads yet. The steps below are for the first release. Files will be published on [GitHub Releases](https://github.com/jameslapc/liberalis-control-center/releases). You do not need Python, and you do not need a terminal.

**Windows and macOS support is experimental** until real-hardware testing is done. Linux is the primary tested desktop.

### Windows (experimental)

1. Download `LiberalisControlCenter-Setup-<version>.exe`.
2. Double-click the file.
3. Windows SmartScreen will likely show **Windows protected your PC** and **Unknown publisher**, because the setup file is unsigned. Click **More info**, then **Run anyway**.
4. Follow the setup window. It installs for your user only, so Windows should not ask for an administrator password. If the Microsoft Edge WebView2 Runtime is missing, setup installs it for your user.
5. Leave **Create a desktop shortcut** unchecked unless you want one. The Start Menu shortcut is always created.
6. Open **Liberalis Control Center** from the Start Menu.

To uninstall, open **Settings → Apps → Installed apps**, choose **Liberalis Control Center**, and uninstall. Setup asks whether to also delete your settings. The default answer is No, so router passwords and preferences stay unless you choose Yes.

### macOS Apple Silicon / arm64 only (experimental)

1. Download `LiberalisControlCenter-<version>-macos-arm64.dmg`.
2. Double-click the disk image.
3. Drag **Liberalis Control Center** onto the **Applications** folder in that window.
4. Open **Liberalis Control Center** from Applications.
5. The first launch is blocked because the app is not notarized. The dialog reads: **"Liberalis Control Center" Not Opened. Apple could not verify "Liberalis Control Center" is free of malware**. Click **Done**.
6. Open **System Settings → Privacy & Security**, then click **Open Anyway** next to the Liberalis Control Center message. macOS asks for your administrator password or Touch ID. Confirm **Open**.

To uninstall, drag **Liberalis Control Center** from Applications to the Trash. Saved settings stay in `~/.config/liberalis-control-center` unless you delete that folder yourself.

### Linux

1. Download `LiberalisControlCenter-<version>-x86_64.AppImage`.
2. Right-click the file, open **Properties**, and turn on **Allow executing as program**. On some file managers the checkbox is **Allow executing file as program**.
3. Double-click the AppImage to start Liberalis Control Center.

The AppImage tries to open a desktop window. If this computer does not have the window toolkit, it opens in your browser instead.

To uninstall, delete the AppImage. Saved settings stay in `~/.config/liberalis-control-center` unless you delete that folder yourself.

Each release also includes `SHA256SUMS.txt`, `LICENSE`, `OFL.txt`, and `THIRD_PARTY_NOTICES.txt`.

On first run, settings from an older install are copied into `~/.config/liberalis-control-center`. The previous settings folder is left in place.

## Demo mode

The installed app can start in demo mode from a shortcut or by opening it with `--demo`. Demo mode always shows a **DEMO MODE** label at the top.

The desktop window starts a local backend on this computer only, waits until that backend answers, and then opens the page on the port the backend actually bound. It does not use port 8790 unless you start browser mode yourself.

## Advanced: install from source

You need **Python 3.10 or newer**. More detail is in [docs/source-install.md](docs/source-install.md).

```
git clone https://github.com/jameslapc/liberalis-control-center.git
cd liberalis-control-center
./install.sh
```

On Windows, use this in place of `./install.sh`:

```
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

Demo mode from source: `python3 desktop_app.py --demo`.

## Reporting a problem

Open an issue at [GitHub Issues](https://github.com/jameslapc/liberalis-control-center/issues). Do not paste router passwords, IMEI, ICCID, phone numbers, or a Raw Snapshot JSON file into a public issue.

## Credits

Created and directed by jameslapc.
Code written with Grok (xAI). Code review and security testing with Claude (Anthropic).

This is an independent project. It is not affiliated with or endorsed by Suncomm, Quectel, xAI or Anthropic. Suncomm is a trademark of its owner.

The passthrough idea was inspired by QModem by FUjr ([QModem](https://github.com/FUjr/QModem)), pointed out via ElReyDeHotspot / Chester Tech Repairs ([LettucePi-K45](https://github.com/ElReyDeHotspot/LettucePi-K45)). No code from either was used.

The Exo 2 font is bundled under the SIL Open Font License (see static/fonts/OFL.txt).

## License

`SPDX-License-Identifier: GPL-3.0-or-later`

Licensed under the **GNU General Public License v3.0 or later** (see `LICENSE`). Copyright (C) 2026 jameslapc.
