# Repository guidance

- Work in an isolated checkout; preserve existing behavior, licenses, source pins, and local data.
- Run `python3 -B -m unittest discover -s tests -v` for mocked reader/codec/APK metadata checks. Do not run a live Waydroid session, install APKs, fetch images, modify networking/firewalls, or control the display without explicit authorization. Preserve the source-only .gitignore allowlist.
- Run `python3 -B .github/ci/check-source.py` with the same shell/Ruff tools as CI. Do not import or execute installation scripts for syntax checks.
- Pin third-party GitHub Actions to reviewed commits; use read-only CI permissions and redacted secret checks. Never bypass failing tests or advisories. Document test scope and limitations; publish only verified changes after review.
- Keep credentials, device identifiers, local paths, personal logs and private environment details out of commits.
