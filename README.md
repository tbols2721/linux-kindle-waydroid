# Linux Kindle Waydroid

Run the Android Kindle app in a resizable X11 window on Linux. Kindle handles sign-in, downloads, and reading. The launcher runs Weston on a private TigerVNC display. The viewer connects through a local Unix socket. Both servers disable network listeners.

## Tested configuration

| Component | ARM64 reference build | x86-64 build |
| --- | --- | --- |
| Host | Ubuntu 24.04 LTS, ARM64-only CPU, XFCE on X11 | Debian 13, AMD x86-64 CPU, XFCE on X11, Docker installed |
| Android | Waydroid 1.6.3, Android 13 (SDK 33), LineageOS 20 GAPPS, MAINLINE vendor | Waydroid 1.6.3, Android 13 (SDK 33), LineageOS 20 GAPPS x86_64 (20260927), MAINLINE vendor, libndk 0.2.3 |
| Desktop | Weston 13.0.0, TigerVNC 1.13.1, GTK-VNC 1.3.1, python3-gbinder 1.3.1 | Weston 14.0.2, TigerVNC 1.15.0, GTK-VNC 1.5.0, python3-gbinder 1.3.1 |
| Kindle | Android 8.160.1.0, version code 1286555211, arm64-v8a | The same build, installed from a standalone APK |

The viewer checks for SDK 33 before calling the Android window manager. The reference images and codec fix target ARM64-only machines. Kindle ships only ARM builds, so an x86-64 host uses Waydroid's x86_64 images with ARM translation. See [Install on an x86-64 host](#install-on-an-x86-64-host). On the x86-64 build, Kindle starts, reaches the network and signs in, and the live resize check passes.

## Install on a fresh ARM64-only host

1. Enable the official Waydroid package repository for Ubuntu. The host kernel needs Android Binder support. Set up the packages from an X11 desktop session. [Waydroid installation guide](https://docs.waydro.id/usage/install-on-desktops)

   ```bash
   sudo apt update
   sudo apt install waydroid weston tigervnc-standalone-server xauth xdotool util-linux \
       python3-gi python3-gbinder gir1.2-gtk-3.0 gir1.2-gtk-vnc-2.0 e2fsprogs curl unzip
   ```

2. From this checkout, download the reference system and vendor images into a new directory. The script checks the upstream archive hashes and the extracted image hashes before it publishes the pair to that directory. The install commands below are for a fresh Waydroid installation. [Waydroid image installation](https://docs.waydro.id/faq/using-custom-waydroid-images)

   ```bash
   ./fetch-images.sh "$HOME/kindle-waydroid-images"
   sudo install -d /etc/waydroid-extra/images
   sudo install -m 0644 "$HOME/kindle-waydroid-images/"{system,vendor}.img /etc/waydroid-extra/images/
   sudo waydroid init -s GAPPS
   sudo ./configure-codecs.py --apply
   sudo systemctl enable --now waydroid-container
   ```

   The tested vendor image advertises an unavailable OMX service. Kindle can hang during codec discovery even when reading silently. The configuration script checks the vendor hash, removes that declaration from a local manifest overlay, enables Codec2 and refreshes Waydroid offline. Running `./configure-codecs.py` alone checks the configuration. Close Waydroid before applying it.

3. Install the desktop entry as your regular user. Keep the checkout at its installed path. Close any other Waydroid session, then open Android for first-time setup.

   ```bash
   ./install-desktop.py
   ./launch-kindle-android.sh --setup
   ```

4. Install **Amazon Kindle** from Google Play inside Android. If you already have a trusted, compatible standalone APK, run `waydroid app install /path/to/Kindle.apk` in a second terminal while the setup window is open. The SHA-256 of the standalone reference APK is `0163539149e17f25d469ce37982116b9fc54f94f5d63d1a85c79ab142ad54b04`. Play may deliver a different build. The project distributes only the launcher and setup files. [Amazon Kindle on Google Play](https://play.google.com/store/apps/details?id=com.amazon.kindle) · [Waydroid Play certification, if prompted](https://docs.waydro.id/faq/google-play-certification)

5. Close the setup window and open **Kindle for Android** from the desktop menu. Sign in inside the app. Closing the reader stops its dedicated Waydroid session.

## Install on an x86-64 host

Kindle's Android builds contain only ARM code. An ARM64 host runs them natively. On x86-64, Waydroid's x86_64 image runs them through Google's libndk translation. These steps need no Google account.

1. Install the packages from step 1 above, plus the APK checking tools. The kernel needs Android Binder support; Debian's `binder_linux` module provides it.

   ```bash
   sudo apt install waydroid weston tigervnc-standalone-server xauth xdotool util-linux \
       python3-gi python3-gbinder gir1.2-gtk-3.0 gir1.2-gtk-vnc-2.0 e2fsprogs curl unzip \
       apksigner aapt
   ```

2. Initialize Waydroid with its official x86_64 images, which Waydroid downloads itself. Skip `fetch-images.sh` and `configure-codecs.py`; both target the ARM64 vendor image, and the codec hang did not occur on the x86_64 image.

   ```bash
   sudo waydroid init -s GAPPS
   sudo systemctl enable --now waydroid-container
   ```

3. Add ARM translation. The script runs [waydroid_script](https://github.com/casualsnek/waydroid_script) at a pinned commit. That tool downloads libndk, checks its MD5, copies it into Waydroid's overlay directory and sets the native-bridge properties. `--remove` undoes it.

   ```bash
   sudo ./install-arm-translation.sh
   ```

4. If the host runs Docker, let Android traffic past Docker's firewall. Otherwise Kindle reports no internet connection. Docker drops forwarded packets, and Waydroid's own nftables accept rule cannot override that. The script accepts the `waydroid0` bridge in Docker's `DOCKER-USER` chain and reapplies the rules whenever Docker starts. `--remove` undoes it.

   ```bash
   sudo ./allow-docker-forwarding.sh
   ```

5. Install the desktop entry and open Android, as in step 3 above.

   ```bash
   ./install-desktop.py
   ./launch-kindle-android.sh --setup
   ```

6. Download the Google Play edition of Kindle as a standalone APK. The tested file is version 8.160.1.0 (version code 1286555211, arm64-v8a) from APKMirror. Its SHA-256 is `0ba615b6547d92255e7f5ce1a690cec056c43cd022d3062b9af33fa72dfda1c9`. APKPure serves the Fire tablet edition, which Android refuses with `INSTALL_FAILED_DUPLICATE_PERMISSION`. With the setup window open, run:

   ```bash
   ./install-kindle-apk.py ~/Downloads/com.amazon.kindle_*.apk
   ```

   The script checks that Amazon's Kindle certificate signs the APK and that it is the Google Play edition. It checks that Android supports the APK's native code, then installs the app. `--check` only checks the file.

7. Close the setup window and open **Kindle for Android** from the desktop menu. Sign in inside the app.

## Reading and resizing

Drag a window edge or maximize the reader. When you pause the drag, the viewer resizes the private TigerVNC display and Weston to the window's size in physical pixels. Android then lays out the page at that resolution. The book stays open. Text can look soft during the drag. Weston supports up to 8192 pixels per axis. Larger windows scale to fit.

The reader saves the window size under `$XDG_STATE_HOME/kindle-android` or `~/.local/state/kindle-android`. Kindle preserves the shape of fixed-layout pages. In the tested fixed-layout book, double-clicking text zoomed to 2× and double-clicking again restored the full page.

For the reader session, the launcher sets `persist.waydroid.no_background_subsurface=true` before opening the Android window. This lets the window return to its original size after you maximize it. The launcher restores the previous property value when you close the reader.

The reader enables Android’s persistent **Stay awake while plugged in** setting. Waydroid reports virtual AC power, so the Android display can stay awake when you leave the window idle. Screen blanking is also disabled on the reader’s private X server. Your Linux desktop controls its own monitor and suspend timers.

If the reader goes black or Android returns to its home screen, open **Kindle for Android** from the desktop menu again. You may briefly see the Android interface while the launcher restores Kindle in the same session. The **Reopen Kindle** action also works. If an Android permission prompt caused the black screen, the launcher shows the full Android interface so you can answer it, then restores Kindle.

During startup the reader shows **Starting Android**, then **Opening Kindle**. If Android fails to finish booting within about a minute, **Retry** restarts Android in the same reader window. After the launch command finishes, the reader waits up to 15 seconds for Kindle to take focus. If display setup or opening Kindle fails, **Retry** tries again in the open session. You can use Android permission and sign-in screens while the notice is visible.

## Copy and paste

The bridge transfers plain text between the desktop clipboard and the local Waydroid clipboard when you use a shortcut in the reader. It keeps clipboard contents out of project files and logs.

| Action | In the focused reader window |
| --- | --- |
| Paste Linux text into an Android text field | Press **Ctrl+V**. |
| Use Android's Paste menu | Press **Ctrl+Shift+V**, then choose **Paste** in Android. |
| Copy selected Android text to Linux | Press **Ctrl+C**, then paste into a Linux app. |
| Export text copied with an Android menu | Choose **Copy** in Android, then press **Ctrl+Shift+C**. |

Copy availability depends on the Android app and the book. The bridge uses Waydroid's clipboard interface and supports UTF-8 text up to 900,000 bytes per paste.

## Verify a rebuild

With the reader open on your X11 desktop, run `./check-reader-resize.py`. This live test requires `gir1.2-wnck-3.0`. It maximizes and restores the window, then checks portrait and landscape sizes. At each step it compares the desktop window, TigerVNC, Weston and Android. It moves the pointer to two positions and checks their coordinates on the private display. Let the test control the pointer until it finishes. It restores the window and pointer afterward.

- Open a downloaded book, turn a page, and resize the window. Check that the reader stays responsive and the entire top toolbar and bottom page controls remain visible.
- Change the height, maximize the reader, then restore it. Confirm that small text becomes sharp after each resize. Test a double-click on a fixed-layout page if the edition supports zoom.
- In an editable field such as Android Settings search, paste a sample such as `café λ` from Linux. Select it, copy it back, and compare the result. Use sample text for the check.

## Automated security checks

CI scans the committed snapshot with checksum-verified, redacted Gitleaks (not Git history). It parses tracked Python and shell code, runs Ruff's four unsafe-execution checks and ShellCheck error-level diagnostics. CodeQL covers ordinary Python source files and blocks high-severity or error-level results; extended or extensionless scripts are covered by the explicit syntax and Ruff checks, not a complete source audit. Synthetic tests run without hardware. There is no resolved Python package dependency graph for this tool; OS and external source dependencies are outside advisory-audit coverage. No device, installer or live system operation is run. Offline checks include synthetic APK metadata accept/refuse cases and codec transformations; no APK is installed or fetched.


The new-reader preflight uses the existing Waydroid container manager's
read-only D-Bus GetSession reply, rather than the CLI status command's
STOPPED fallback on failed D-Bus access. The installed Waydroid upstream
[session contract](https://github.com/waydroid/waydroid/blob/main/tools/actions/container_manager.py)
and [IPC definition](https://github.com/waydroid/waydroid/blob/main/tools/helpers/ipc.py)
support this approach. The helper uses python3-dbus (already required by
Waydroid) and [the D-Bus Python interface](https://dbus.freedesktop.org/doc/dbus-python/dbus.bus.html)
to resolve the already-existing root-owned service without activating it.
Only a successful, well-formed empty session reply admits a new reader.
Service absence, denial, timeout, malformed reply and ownership change stop
the launch. No session details are logged. This is a preflight check, not a
global reservation of the container; concurrent external launches remain
outside the local launcher lock. The existing-session recovery path is unchanged.
The synthetic preflight tests run through CI; real Waydroid validation of
this change still requires a separately authorized disposable environment.
