# Changelog

All notable changes to Suncomm Control Center are listed here.

## [1.6.4] - 2026-12-28

### Added
- Update notifications that ask GitHub for the latest version number and show a banner when a newer version is out.
- A What's new panel that lists the changelog for every version between the one you have and the latest.
- A What's new in this version link on the Connection page, which reads the bundled CHANGELOG.md and works offline.
- Settings to check for updates automatically, include test versions, or check now.

### Changed
- GitHub release notes now come from the matching CHANGELOG.md section.

## [1.6.3] - 2026-12-28

### Fixed
- Opening a saved layout at a tab such as Network now stays on that tab instead of jumping back to Overview.
- A slow reply from the previous tab no longer draws over the tab you just opened.
- If the app cannot tell whether passthrough is on, the Network page says so instead of showing Off.
- The diagnostic export preview now reminds you to check it before you post it.

## [1.6.2] - 2026-12-28

### Added
- First public release of Suncomm Control Center for the Suncomm O8 Ultra, with Overview, Live Aiming, bands and tower lock, network tools, devices, VPN, passthrough, Tailscale, AT console, and demo mode.

### Fixed
- Bands & Tower Lock and Network open again after a JavaScript error that stopped those tabs.
- Band and network-mode changes are compared with a readback, and a radio bounce always tries to turn the radio back on.
- SSH mode reports passthrough as unknown when it cannot read the setting, instead of showing Off.
