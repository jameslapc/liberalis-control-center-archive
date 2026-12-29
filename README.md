# Suncomm Control Center

Suncomm Control Center is a desktop app for the **Suncomm O8 Ultra** 5G router. It shows, in plain words, how the router is doing, and it keeps working while the router is in IP passthrough.

It is made for the Suncomm O8 Ultra. It is not affiliated with Suncomm or Quectel.

## What it does

- **Overview:** signal strength, signal quality, bands in use, carrier aggregation and temperatures, with a plain summary at the top.
- **Live Aiming:** signal readings once a second, to help you find the best spot for the router.
- **Bands & Tower Lock:** see and change the bands the modem uses, scan nearby towers and lock to one tower.
- **Network & 2.5G Port:** passthrough state, port roles, TTL, APN profiles, fan target and a latency check.
- **Connected Devices:** the devices the router can see.
- **VPN (WireGuard):** import a WireGuard file, preview the change, apply it, turn it off, or restore the previous settings.
- **Passthrough:** turn IP passthrough on or off with a safety check, and use the **Keep Suncomm Reachable** section on the same page: check whether the router is still reachable, generate the Asuswrt-Merlin script, or copy snippets for OpenWrt and pfSense / OPNsense, plus a direct LAN / USB fallback.
- **Tailscale:** guarded remote access. Demo mode still runs the full guarded flow: preflight checks, install or update, join with a login URL or an auth key (used once, never saved or logged), disconnect or log out. Live Tailscale install and join need a router shell, which this app no longer uses. When IP Passthrough is on, a banner explains that Tailscale on the Suncomm reaches only the Suncomm itself.
- **AT Console & SMS:** send standard modem AT commands through the router web API (`/wapi` `lte.at_cmd`) and read or delete text messages.
- **Connection:** choose demo mode or connect to your router with the web password. SSH is not used.

The app talks to the Suncomm only through the HTTP `/wapi` JSON RPC. Firmware 9.9.8 does not start SSH by default. This app doesn't need it.

Each page starts with a short summary. Press 1 to 9, then 0, to move between pages in sidebar order, or R to refresh.

## Interface layouts

Five layouts are available: Classic, Merlin, GL.iNet and Signal Wall arrived in v1.4, and LuCI arrived in v1.5. Use the layout switcher in the top bar, or the **Interface Layout** card on the Connection page:

- **Classic:** the original layout.
- **Merlin:** a compact router-console layout with a status strip and key-value tables.
- **GL.iNet:** airy rounded cards, a connection-flow banner and quick controls on the Overview.
- **Signal Wall:** a dense telemetry wall with a top navigation bar.
- **LuCI:** a technical, minimal layout inspired by OpenWrt's LuCI (added in v1.5).

The layout changes right away, without a reload. It is saved in this browser and in the app settings (`ui_layout` in `~/.config/suncomm-ui/config.json`).

## Supported hardware

Tested on one Suncomm O8 Ultra with a Quectel RM551E-GL on T-Mobile; other models may not work.

Not yet proven on a real router: turning passthrough on or off from this app, the optional backup-address change (Case B), and a real VPN connection. Try those only when you can reach the router in person.

## Safety notes

- **Lock the SIM before turning passthrough on.** If SIM selection is automatic, the router can hunt through empty slots and drop the connection. Before turning passthrough on, the app locks the SIM slot in use, reads the setting back, and stops if the lock did not stick or the slot in use is unknown.
- **Turning passthrough off restarts the router.** The 2.5G port also leaves the router's LAN, so a cable in that port must move to a 1G port. The app warns you before it does this.
- **Backups come first.** The old SIM settings are saved before any SIM change, and the previous VPN settings are saved before any VPN change, so you can go back.
- **Preview and confirm.** Changes that can drop the connection show what will happen and ask you to confirm.
- **Private details are removed.** Passwords, IMEI, ICCID, phone numbers, cell IDs, MAC addresses and public IP addresses are removed from reports and logs. Your router password is saved only on your own computer.
- The app never flashes firmware.

## Download and install

Download the file for your computer from [GitHub Releases](https://github.com/jameslapc/suncomm-control-center/releases). You do not need Python, and you do not need a terminal.

**Windows and macOS support is experimental** until real-hardware testing is done. Linux is the primary tested desktop.

On Windows, saved settings live under your user profile folder and rely on that folder's permissions. The Unix `0600` file mode is not promised on Windows.

### Windows (experimental)

1. Download `SuncommControlCenter-Setup-<version>.exe`.
2. Double-click the file.
3. Windows SmartScreen will likely show **Windows protected your PC** and **Unknown publisher**, because the setup file is unsigned. Click **More info**, then **Run anyway**.
4. Follow the setup window. It installs for your user only, so Windows should not ask for an administrator password. If the Microsoft Edge WebView2 Runtime is missing, setup installs it for your user.
5. Leave **Create a desktop shortcut** unchecked unless you want one. The Start Menu shortcut is always created.
6. Open **Suncomm Control Center** from the Start Menu.

To uninstall, open **Settings → Apps → Installed apps**, choose **Suncomm Control Center**, and uninstall. Setup asks whether to also delete your settings. The default answer is No, so router passwords and preferences stay unless you choose Yes.

### macOS Apple Silicon / arm64 only (experimental)

1. Download `SuncommControlCenter-<version>-macos-arm64.dmg`.
2. Double-click the disk image.
3. Drag **Suncomm Control Center** onto the **Applications** folder in that window.
4. Open **Suncomm Control Center** from Applications.
5. The first launch is blocked because the app is not notarized. The dialog reads: **"Suncomm Control Center" Not Opened. Apple could not verify "Suncomm Control Center" is free of malware**. Click **Done**.
6. Open **System Settings → Privacy & Security**, then click **Open Anyway** next to the Suncomm Control Center message. macOS asks for your administrator password or Touch ID. Confirm **Open**.

To uninstall, drag **Suncomm Control Center** from Applications to the Trash. Saved settings stay in `~/.config/suncomm-ui` unless you delete that folder yourself.

### Linux

1. Download `SuncommControlCenter-<version>-x86_64.AppImage`.
2. Right-click the file, open **Properties**, and turn on **Allow executing as program**. On some file managers the checkbox is **Allow executing file as program**.
3. Double-click the AppImage to start Suncomm Control Center.

The AppImage tries to open a desktop window. If this computer does not have the window toolkit, it opens in your browser instead.

To uninstall, delete the AppImage. Saved settings stay in `~/.config/suncomm-ui` unless you delete that folder yourself.

Each release also includes `SHA256SUMS.txt`, `LICENSE`, `OFL.txt`, and `THIRD_PARTY_NOTICES.txt`.

### Demo mode

The installed app can start in demo mode from a shortcut or by opening it with `--demo`. Demo mode always shows a **DEMO MODE** label at the top.

The desktop window starts a local backend on this computer only, waits until that backend answers, and then opens the page on the port the backend actually bound. It does not use port 8790 unless you start browser mode yourself.

## Advanced: install from source (for developers)

These steps are for people who already use a terminal. Normal installs should use the downloads above.

You need **Python 3.10 or newer**. The scripts create a private `.venv`, install the desktop window library, and add a menu / Start Menu entry. Re-running the installer upgrades in place. None of these steps need administrator rights, and none of them change saved router settings in `~/.config/suncomm-ui`.

**Linux and macOS**

```
git clone https://github.com/jameslapc/suncomm-control-center.git
cd suncomm-control-center
./install.sh
```

**Windows**

```
git clone https://github.com/jameslapc/suncomm-control-center.git
cd suncomm-control-center
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

Add a Desktop shortcut with `-Desktop`. If Python is missing, install it from [python.org](https://www.python.org/downloads/) or with `winget install Python.Python.3.12`.

- Linux copies the app to `~/.local/share/suncomm-control-center`, adds **Suncomm Control Center** to the applications menu, and installs the `suncomm-control-center` command in `~/.local/bin`.
- macOS copies the app to `~/Library/Application Support/SuncommControlCenter` and adds a clickable **Suncomm Control Center.app** in `~/Applications`.
- Windows copies the app to `%LOCALAPPDATA%\SuncommControlCenter` and uses `pythonw.exe` so no console window flashes open.

If the Linux desktop window toolkit is missing, the installer still finishes and the app opens in your browser. Distro packages that enable the native window:

- Debian / Ubuntu: `python3-gi` `gir1.2-webkit2-4.1` `gir1.2-gtk-3.0`
- Fedora: `python3-gobject` `gtk3` `webkit2gtk4.1`
- Arch Linux: `python-gobject` `webkit2gtk-4.1` `gtk3`

Release archives for developers are also published: `SuncommControlCenter-windows-x64.zip`, `SuncommControlCenter-macos-arm64.zip`, and `SuncommControlCenter-linux-x64.tar.gz`.

**Uninstall a source install**

```
# Linux / macOS — keeps ~/.config/suncomm-ui
./uninstall.sh
# also delete saved settings
./uninstall.sh --purge-config

# Windows — keeps saved settings
powershell -ExecutionPolicy Bypass -File .\uninstall.ps1
powershell -ExecutionPolicy Bypass -File .\uninstall.ps1 -PurgeConfig
```

`./install-desktop.sh` and `./uninstall-desktop.sh` still work; they call the scripts above. `./uninstall-desktop.sh --all` is the same as `--purge-config`.

**Run from source without installing**

```
python3 -m venv .venv
# Linux / macOS
.venv/bin/pip install -r requirements-desktop.txt
.venv/bin/python desktop_app.py --demo

# Windows
.\.venv\Scripts\pip install -r requirements-desktop.txt
.\.venv\Scripts\python desktop_app.py --demo
```

Or, after the virtual environment exists:

    ./SuncommControlCenter --demo

### Browser mode (optional)

If the desktop window toolkit is missing, you can still use the app in a browser on the same computer:

    ./run.sh --browser --demo
    suncomm-control-center --browser --demo --port 8790

Browser mode listens only on 127.0.0.1 (port 8790 by default).

## Credits

The passthrough idea was inspired by QModem by FUjr (https://github.com/FUjr/QModem), pointed out via ElReyDeHotspot / Chester Tech Repairs (https://github.com/ElReyDeHotspot/LettucePi-K45). No code from either was used.

The Exo 2 font is bundled under the SIL Open Font License (see static/fonts/OFL.txt).

Created and directed by jameslapc.
Code written with Grok (xAI). Code review and security testing with Claude (Anthropic).

This is an independent project. It is not affiliated with or endorsed by Suncomm, Quectel, xAI or Anthropic.

## New in v1.5

- **Signal History Graphs & Tower / Band Drop Log:** Local SQLite store (`~/.config/suncomm-ui/signal_history.db`, in-memory in `--demo` mode) with 15m/1h/6h/24h inline SVG charts for RSRP, SINR, and RSRQ plus automatic logging of PCI, Cell ID, CA band, and 5G/LTE mode transitions.
- **Live Antenna-Aiming Mode:** Giant scannable RSRP & SINR readouts, configurable 1s/2s/3s polling interval, Peak Hold + live delta from peak, live composite signal quality bar, PCI/Band/Cell ID pill, and optional Web Audio pitch tone (OFF by default).
- **Sanitized Diagnostic Export:** Live-previewed Forum/Group Markdown summary (one-click Copy) and Download JSON snapshot with automatic redaction of IMEI, ICCID, IMSI, phone numbers, WAN/public IPs, passwords, SSH/VPN keys, and Wi-Fi passphrases.
- **Connectivity Watchdog / Auto-Heal:** Strictly OFF by default, configurable targets/interval/failures, `log_only` (default) or clean-room `AT+CFUN=0/1` radio reset, server-enforced 10-minute cooldown and max 3 resets/hour anti-bootloop cap, plus safe demo simulation. *(preview only, not active)*
- **LuCI Layout + Dark / Light Mode:** 5th live-switchable layout (`luci`) inspired by OpenWrt/LuCI technical minimalism, plus a live Dark / Light color mode toggle (`ui_theme`) persisted across reloads and all 5 layouts.

## New in v1.6

- **Unified Passthrough tab:** the separate Keep Suncomm Reachable page is folded into one **Passthrough** tab with the passthrough controls, live status, the lock-out safety check, and the Keep Suncomm Reachable guide, plus a one-line tip linking to the SIM slot lock on **Bands & Tower Lock** with copyable snippets for Asuswrt-Merlin (secondary WAN IP 192.168.88.2/24 by default, or the matching address in your Suncomm's subnet; follows the Suncomm address set in Connection, + source NAT), OpenWrt (WAN alias), pfSense / OPNsense (Virtual IP + Outbound NAT) and direct LAN / USB access. Old `#keep` links open the Passthrough tab.
- **Guarded Tailscale tab:** preflight safety checks (architecture, /overlay free space of at least 25 MB, control-plane reachability), an IP Passthrough banner, status, install / update with dry run, join by interactive login URL (recommended) or auth key, Accept DNS and Accept Routes off by default, optional advertised subnet, start on boot, disconnect and logout with confirmation. Works in demo mode.
- **Diagnostic export:** Tailscale auth keys (`tskey-...`) and Tailscale IPs (100.64.0.0/10) are redacted in the Markdown and JSON exports.
- **SIM slot lock moved:** the SIM slot lock card now lives on **Bands & Tower Lock**, next to the other modem settings. The Passthrough tab keeps a one-line tip with an **Open SIM Slot Lock** button that jumps there. The GL.iNet quick tile and NOC quick action for SIM Slot Lock open Bands & Tower Lock too.
- **Custom Suncomm address everywhere:** if you change the Suncomm Host / IP in Connection, the Passthrough status, recovery steps, Case B notes, the generated Asuswrt-Merlin script, the OpenWrt / pfSense / direct-access snippets and the Tailscale default advertised subnet all follow it (for example 192.168.50.1 gives 192.168.50.2 as the secondary address and 192.168.50.0/24 as the subnet). If the host is not an IPv4 address, the factory default 192.168.88.1 is used.
- **Carrier APN presets:** the Network tab has a **Carrier Quick-Fill Presets** picker above the Add APN form (T-Mobile, AT&T, Verizon, Visible, Mint Mobile, US Mobile, FirstNet, Boost / Dish, Google Fi, or Custom APN). Picking one fills the name and APN; nothing is saved until you click Add APN. Carrier detection also recognises more US and Canadian networks.


## New in v1.6.1

- **Local server protection:** browser mode now validates `Host`, `Origin`, and `Content-Type: application/json` on POST requests (blocking CSRF and DNS rebinding), and clears the saved router password when the host changes unless a new password is sent.
- **Connection input validation:** strict validation of `host`, `port`, `ssh_port`, `ssh_user`, and `at_device` on both save and load, `shlex.quote()` in SSH AT scripts, and `--` before every SSH destination.
- **Accurate tower locking:** LTE neighbor rows now send `rat: "LTE"`, **Unlock All Cells** clears both 5G NR and LTE locks, and SSH mode explicitly rejects unsupported LTE locks instead of silently sending 5G.
- **Router refusal & readback checks:** WAPI band/passthrough updates and SSH AT commands check for errors and verify readback; `radio_bounce` retries `AT+CFUN=1` up to 3 times and confirms with `AT+CFUN?`.
- **Unified diagnostic sanitizer:** redacts E.164 & formatted phone numbers, full & shortened IPv6, MAC addresses, Cell IDs (in serving cell & event logs), Tailscale MagicDNS names, 15/16-digit IMEI/IMEISV, and inline `password=/token=` pairs. **Note:** the separate **Raw Snapshot JSON** button exports an unredacted snapshot (including IMEI) for local debugging and is labeled accordingly.
- **Connectivity Watchdog (Preview — Disabled in v1.6.1):** live arming is disabled until the background monitoring loop ships in v1.7. Server-side anti-bootloop guardrails (disk-persisted timestamps at `0600`, pre-call counting, monotonic cooldown checks, and manual bounce tracking) are already in place.
- **Case B hidden & surgical Undo:** automated Suncomm-side Case B apply is hidden in v1.6.1 (proven Case A downstream-router guides for Asuswrt-Merlin, OpenWrt, pfSense/OPNsense, and LAN/USB fallback remain active); surgical Undo removes only `suncomm_keep` without overwriting unrelated router settings.
- **Tailscale preflight hardening:** added `/dev/net/tun` (`kmod-tun`) and `/tmp` free RAM (>= 32 MB) checks, upgraded control-plane check to HTTPS/TCP, restricted advertised subnets to private RFC1918/RFC6598 ranges (rejecting `0.0.0.0/0` and public CIDRs), and added `trap` cleanup for the temporary auth-key file.
- **Separate Demo vs. Live signal history:** mode switches swap cleanly between in-memory demo history and `0600` file-backed live history (`0700` directory), and demo seeding refuses to touch file-backed stores.

## New in v1.6.2

- **Bands & Tower Lock and Network tabs:** fixed a JavaScript error that stopped both tabs from opening (five list lookups used the single-element helper). A real headless-browser smoke test now opens every tab in all five layouts and presses Apply Bands, an LTE Lock row, Unlock All and the APN buttons.
- **SSH mode passthrough state:** when the passthrough state cannot be read over SSH, the Passthrough page now says it is unknown instead of showing OFF.
- **Diagnostic export:** the SIM slot lock mode is now included instead of showing as unknown.
- **Band changes are compared with the readback:** after applying bands or network mode (WAPI and SSH), the app reads them back. If the router stayed on different bands or mode, the app reports an error saying what the router stayed on. If the readback fails, it reports "sent, not confirmed" instead of success.
- **Radio bounce recovery:** even if the radio-off command (AT+CFUN=0) times out or errors, the app always runs the AT+CFUN=1 recovery (up to 3 attempts) and checks AT+CFUN?, and notes the AT+CFUN=0 problem in the result.
- **Hidden features refused by the server:** saving the Watchdog as enabled, and the automated Case B preview and apply routes, now return an error in v1.6.2. Surgical Case B Undo still works.
- **Watchdog memory after demo to live:** switching from demo to live mode now points the Watchdog at its saved state file and reloads it without a restart.
- **Sanitizer:** spaced international phone numbers (for example +44 20 7946 0958) and dashed MAC addresses (for example aa-bb-cc-dd-ee-ff) are now redacted.
- **Tailscale:** advertised subnets are limited to RFC1918 private ranges (10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16); Tailscale's own 100.64.0.0/10 range is rejected. The temporary auth-key file is also removed if the session is hung up or interrupted.
- **License headers:** SPDX and copyright lines added to the remaining source files and the generated Merlin script; the #! line stays first in every executable script.

## New in v1.7.0

- **Web API only:** the app no longer uses SSH. Login is the router web password. AT Console, overview, bands, SMS, passthrough, VPN, and the other live pages go through `/wapi`.
- **Firmware 9.9.8 does not start SSH by default. This app doesn't need it.** Core features keep working through the web API.
- **Saved SSH settings:** an old `ssh` or `auto` connection mode is treated as web API mode. SSH username, key, and AT device settings are ignored.
- **Tailscale and Keep Suncomm Reachable:** demo mode still shows the guarded Tailscale flow and the Keep Suncomm Reachable scenarios. Live Tailscale install and Case B shell changes are not available without a router shell. Passthrough on/off still uses `/wapi`.
- **Live Case B Undo is gone too.** Anyone who applied Case B with an older version should undo Case B with that older version BEFORE updating to 9.9.8.

## New in v1.6.3

- **Direct tab links:** opening a saved non-Classic layout at a tab such as `/#network` stays on that tab instead of being replaced by Overview.
- **Slow tab switches:** a late reply from the previous tab no longer draws over the tab now on screen. Button actions that finish after you leave a tab also skip redrawing that old page.
- **Unknown passthrough on Network:** if this connection mode cannot read the passthrough state, the Network banner says it could not tell, instead of showing Off.
- **Diagnostic export:** the preview now reminds you to check it before you post it.

## License

`SPDX-License-Identifier: GPL-3.0-or-later`

Licensed under the **GNU General Public License v3.0 or later** (see `LICENSE`). Copyright (C) 2026 jameslapc.
