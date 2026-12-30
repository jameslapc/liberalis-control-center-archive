# Changelog

Release notes for Liberalis Control Center, formerly Suncomm Control Center.

## New in v1.7.1

- **Tailscale setup was removed.** The Tailscale page, demo flow, and backend endpoints are gone. Old saved settings that still mention Tailscale load normally and those keys are ignored.
- **macOS zip install:** `install.sh` finds the app inside `Suncomm Control Center.app` and installs the verified download, including when the script is run on its own.
- **Windows setup:** a silent install no longer stops on a WebView2 message, and it exits with an error if the runtime cannot be installed. Setup no longer offers an all-users install for a per-user folder.
- **Interrupted install:** if an upgrade is killed while the old copy is moved aside, the next run restores that copy and removes leftover backup folders.
- **Status checks:** the page does not start another status request while one is still running, and it starts a fresh one if a request hangs for about 3 minutes.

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

## New in v1.6

- **Unified Passthrough tab:** the separate Keep Suncomm Reachable page is folded into one **Passthrough** tab with the passthrough controls, live status, the lock-out safety check, and the Keep Suncomm Reachable guide, plus a one-line tip linking to the SIM slot lock on **Bands & Tower Lock** with copyable snippets for Asuswrt-Merlin (secondary WAN IP 192.168.88.2/24 by default, or the matching address in your Suncomm's subnet; follows the Suncomm address set in Connection, + source NAT), OpenWrt (WAN alias), pfSense / OPNsense (Virtual IP + Outbound NAT) and direct LAN / USB access. Old `#keep` links open the Passthrough tab.
- **Guarded Tailscale tab:** preflight safety checks (architecture, /overlay free space of at least 25 MB, control-plane reachability), an IP Passthrough banner, status, install / update with dry run, join by interactive login URL (recommended) or auth key, Accept DNS and Accept Routes off by default, optional advertised subnet, start on boot, disconnect and logout with confirmation. Works in demo mode.
- **Diagnostic export:** Tailscale auth keys (`tskey-...`) and Tailscale IPs (100.64.0.0/10) are redacted in the Markdown and JSON exports.
- **SIM slot lock moved:** the SIM slot lock card now lives on **Bands & Tower Lock**, next to the other modem settings. The Passthrough tab keeps a one-line tip with an **Open SIM Slot Lock** button that jumps there. The GL.iNet quick tile and NOC quick action for SIM Slot Lock open Bands & Tower Lock too.
- **Custom Suncomm address everywhere:** if you change the Suncomm Host / IP in Connection, the Passthrough status, recovery steps, Case B notes, the generated Asuswrt-Merlin script, the OpenWrt / pfSense / direct-access snippets and the Tailscale default advertised subnet all follow it (for example 192.168.50.1 gives 192.168.50.2 as the secondary address and 192.168.50.0/24 as the subnet). If the host is not an IPv4 address, the factory default 192.168.88.1 is used.
- **Carrier APN presets:** the Network tab has a **Carrier Quick-Fill Presets** picker above the Add APN form (T-Mobile, AT&T, Verizon, Visible, Mint Mobile, US Mobile, FirstNet, Boost / Dish, Google Fi, or Custom APN). Picking one fills the name and APN; nothing is saved until you click Add APN. Carrier detection also recognises more US and Canadian networks.

## New in v1.5

- **Signal History Graphs & Tower / Band Drop Log:** Local SQLite store (`~/.config/suncomm-ui/signal_history.db`, in-memory in `--demo` mode) with 15m/1h/6h/24h inline SVG charts for RSRP, SINR, and RSRQ plus automatic logging of PCI, Cell ID, CA band, and 5G/LTE mode transitions.
- **Live Antenna-Aiming Mode:** Giant scannable RSRP & SINR readouts, configurable 1s/2s/3s polling interval, Peak Hold + live delta from peak, live composite signal quality bar, PCI/Band/Cell ID pill, and optional Web Audio pitch tone (OFF by default).
- **Sanitized Diagnostic Export:** Live-previewed Forum/Group Markdown summary (one-click Copy) and Download JSON snapshot with automatic redaction of IMEI, ICCID, IMSI, phone numbers, WAN/public IPs, passwords, SSH/VPN keys, and Wi-Fi passphrases.
- **Connectivity Watchdog / Auto-Heal:** Strictly OFF by default, configurable targets/interval/failures, `log_only` (default) or clean-room `AT+CFUN=0/1` radio reset, server-enforced 10-minute cooldown and max 3 resets/hour anti-bootloop cap, plus safe demo simulation. *(preview only, not active)*
- **LuCI Layout + Dark / Light Mode:** 5th live-switchable layout (`luci`) inspired by OpenWrt/LuCI technical minimalism, plus a live Dark / Light color mode toggle (`ui_theme`) persisted across reloads and all 5 layouts.
