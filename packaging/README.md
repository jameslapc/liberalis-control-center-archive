# Packaging notes

Copyright (C) 2026 jameslapc
SPDX-License-Identifier: GPL-3.0-or-later

## Update the WebView2 bootstrapper hash

The Windows setup embeds Microsoft's Evergreen WebView2 bootstrapper. That download URL always serves the current bootstrapper, so the pinned SHA-256 in this repository goes stale when Microsoft publishes a new file.

1. Download the bootstrapper from the same URL used by the build:

   ```
   curl -fsSL -o MicrosoftEdgeWebview2Setup.exe "https://go.microsoft.com/fwlink/p/?LinkId=2124703"
   ```

2. Compute its SHA-256:

   ```
   sha256sum MicrosoftEdgeWebview2Setup.exe
   ```

   On Windows PowerShell:

   ```
   Get-FileHash -Algorithm SHA256 .\MicrosoftEdgeWebview2Setup.exe
   ```

3. Put the new lowercase hex digest in both places:

   - `WEBVIEW2_SHA256` in `packaging/build.py`
   - the `WebView2Sha256` default in `packaging/windows/suncomm.iss`

4. Rebuild the Windows setup. `packaging/build.py` refuses the download when the hash does not match, and the setup script refuses to run a bootstrapper whose hash does not match the compiled value.

Do not update only one of the two pins. The build hash and the setup hash must name the same bootstrapper.

## AppImage runtime pin

`packaging/build.py` downloads the AppImage type 2 runtime from the dated release `20251108`, not from the moving `continuous` tag. When you move to a newer dated release, update both `APPIMAGE_RUNTIME_URL` and `APPIMAGE_RUNTIME_SHA256`, and confirm the digest against the release asset before committing.
