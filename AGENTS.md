# AGENTS.md

## Project

OTOBANANA audio downloader: a Python local web app (`preview.py` + `index.html`) and a CLI (`main.py`), distributed as a PyInstaller exe. The repo also contains a Chrome login-sync extension, an Android WebView shell, and a Cloudflare Tunnel deploy script.

## Entry points and layout

- `preview.py` — stdlib `ThreadingHTTPServer`, every `/api/*` route, auth, media proxying, and batch download tasks.
- `main.py` — downloader core (`extract`, `download_cast`, `get_extension`) plus the interactive CLI. **The filename is load-bearing**: `preview.py` does `import main`, the PyInstaller spec bundles it, and tests depend on it. Do not rename it.
- `app.py` — desktop entry for the frozen exe; starts `preview.main` in a thread, opens the browser, and copies the extension to `%LOCALAPPDATA%`.
- `index.html` — the entire frontend (no build step, no npm). It is served verbatim. New UI calls need a matching route in `preview.py`.
- `credential_store.py` — encrypted credential persistence.
- `test_auth_bridge.py` — the only working automated test suite.
- `test_tool.py` — stale manual smoke script: imports a nonexistent `だうんろだ` module and hits the live API. Do not treat it as a test.
- `_old_preview.py` — unreferenced legacy prototype; leave it alone.
- `android/`, `chrome-extension/`, `deploy/` — each has its own README; `deploy/DEPLOY.md` is the deployment source of truth.

## Commands

```powershell
python preview.py                     # http://127.0.0.1:8000; port auto-increments up to +49
python app.py                         # same server + opens the default browser
python main.py                        # interactive CLI downloader
python -m unittest test_auth_bridge   # 10 offline tests
pyinstaller OtobananaApp.spec         # exe -> dist/OtobananaApp.exe
gradle -p android assembleDebug       # no Gradle wrapper; needs JDK 17 + Android SDK 34
.\deploy\run_public.ps1 -Password ... # Cloudflare quick tunnel + password-protected service
```

- `requests` is the only third-party Python dependency; there is no requirements file, linter, or typechecker config.
- `OtobananaApp.spec` is gitignored (`*.spec`) but is the actual PyInstaller build source; do not delete it.
- Release APK signing reads `android/gradle.properties` and `android/keystore/`; the keystore is gitignored and losing it breaks upgrades.

## Non-obvious behavior

- All outbound HTTP uses `main.SESSION`, which is configured at import time with proxy auto-detection and `trust_env=False`. Auth headers are applied through `preview._apply_auth`; reuse that session instead of creating ad-hoc ones. Token exchange is the deliberate exception: it tries a direct connection first, then retries through the proxy.
- Dev runs save downloads under the current directory; frozen builds use `~/Music/Otobanana`. Files land at `作者名/标题.ext`, resume through `.part`, and existing files are skipped. Preserve the per-file locking in `_locked_download_cast` when touching download paths.
- `for_men` must send `is_adult=true` or the API returns 400. The `likes` tab also requires a stored user UUID.
- `preview.main()` binds the first free port and writes the actual port back to module-global `PORT`; `app.py` waits on that value.
- Security checks are intentional: the stream/thumb proxy only allows `*.otobanana.com` hosts and refuses redirects; browser Origin is checked; `/api/bridge-login` only accepts localhost + extension origins and a single-use 60-second challenge. Do not weaken these.

## Credentials and sensitive state

- Windows sessions live at `%LOCALAPPDATA%\OtobananaApp\session.dat` (DPAPI-encrypted). Legacy plaintext `otobanana_token.json` is migrated on load.
- Never commit or log tokens, session files, the keystore, or tunnel logs.
- Chrome login sync only works on `127.0.0.1`/`localhost` pages. Public tunnel and Android users must import credentials manually.

## Testing notes

- Tests import `preview` (which imports `main` and probes for proxies), patch module globals, and make no OTOBANANA network calls. Keep them offline.
- Avoid adding new import-time network calls or credential loading; tests and startup rely on the existing module-level state being replaceable.
