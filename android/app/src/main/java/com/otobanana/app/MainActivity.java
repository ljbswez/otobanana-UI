package com.otobanana.app;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.*;
import android.content.pm.ActivityInfo;
import android.content.pm.verify.domain.DomainVerificationManager;
import android.content.pm.verify.domain.DomainVerificationUserState;
import android.net.Uri;
import android.os.*;
import android.provider.Settings;
import android.view.Menu;
import android.view.MenuItem;
import android.webkit.*;
import android.widget.FrameLayout;
import android.widget.TextView;
import android.widget.Toast;
import com.chaquo.python.Python;
import com.chaquo.python.PyObject;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import org.json.JSONObject;
import com.google.zxing.integration.android.IntentIntegrator;
import com.google.zxing.integration.android.IntentResult;
import java.util.concurrent.atomic.AtomicBoolean;

/** Bundled UI uses an authenticated loopback service on the phone. */
public class MainActivity extends Activity {
    private WebView webView;
    private LocalService service;
    private boolean bound;
    private boolean waitingForLinkSetup, loginBusy, callbackBusy;
    private boolean scanAfterPermission;
    private String pendingCallback;
    private GoogleAuthBrowser authBrowser;
    private AtomicBoolean pairingCancelled;
    private final ServiceConnection connection = new ServiceConnection() {
        @Override public void onServiceConnected(ComponentName name, IBinder binder) {
            service = ((LocalService.LocalBinder) binder).service();
            service.whenReady(MainActivity.this::showService);
        }
        @Override public void onServiceDisconnected(ComponentName name) { service = null; }
    };
    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        captureCallback(getIntent());
        authBrowser = new GoogleAuthBrowser(this);
        TextView loading = new TextView(this);
        loading.setText("正在启动手机本地服务…"); loading.setPadding(32, 64, 32, 32);
        setContentView(loading);
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                != android.content.pm.PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 1);
        }
        Intent start = new Intent(this, LocalService.class);
        if (Build.VERSION.SDK_INT >= 26) startForegroundService(start); else startService(start);
        bound = bindService(start, connection, BIND_AUTO_CREATE);
    }
    private NativeAppView nativeView;
    private FrameLayout appFrame;

    private void showService(LocalService ready) {
        if (isFinishing() || isDestroyed() || nativeView != null) return;
        if (ready.error() != null) {
            TextView message = new TextView(this);
            message.setText(ready.error()); message.setTextSize(16); message.setPadding(32, 64, 32, 32);
            setContentView(message); return;
        }
        appFrame = new FrameLayout(this);
        nativeView = new NativeAppView(this, new NativeAppView.Actions() {
            @Override public void scan() { beginScan(); }
            @Override public void importFile() { openCredentialPicker(); }
            @Override public void explore() { openWebPage("/discover"); }
            @Override public void downloads() { openWebPage("/downloads"); }
            @Override public void settings() { nativeView.showSettings(); }
        });
        appFrame.addView(nativeView, new FrameLayout.LayoutParams(-1, -1));
        setContentView(appFrame);
        nativeView.showHome(ready.accountConnected());
        finishPendingLogin();
    }

    private void beginScan() {
        if (loginBusy) return;
        if (Build.VERSION.SDK_INT >= 23 && checkSelfPermission(Manifest.permission.CAMERA)
                != android.content.pm.PackageManager.PERMISSION_GRANTED) {
            scanAfterPermission = true;
            requestPermissions(new String[]{Manifest.permission.CAMERA}, 11);
            return;
        }
        beginScanNow();
    }

    private void beginScanNow() {
        if (loginBusy) return;
        setRequestedOrientation(ActivityInfo.SCREEN_ORIENTATION_PORTRAIT);
        new IntentIntegrator(this).setCaptureActivity(PortraitCaptureActivity.class)
                .setDesiredBarcodeFormats(IntentIntegrator.QR_CODE)
                .setPrompt("Scan the computer login QR code")
                .setBeepEnabled(false).setOrientationLocked(true).initiateScan();
    }

    @Override public void onRequestPermissionsResult(int request, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(request, permissions, results);
        if (request == 11) {
            boolean granted = results.length > 0 && results[0] == android.content.pm.PackageManager.PERMISSION_GRANTED;
            boolean retry = scanAfterPermission; scanAfterPermission = false;
            if (granted && retry) beginScanNow();
            else if (retry) Toast.makeText(this, "需要相机权限才能扫描电脑二维码", Toast.LENGTH_LONG).show();
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    private void openWebPage(String path) {
        if (service == null || nativeView == null) return;
        if (webView == null) {
            webView = new WebView(this);
            WebSettings settings = webView.getSettings();
            settings.setJavaScriptEnabled(true); settings.setDomStorageEnabled(true);
            settings.setSupportMultipleWindows(true);
            settings.setAllowFileAccess(false); settings.setAllowContentAccess(false);
            settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
            webView.setWebChromeClient(new WebChromeClient() {
                @Override public boolean onCreateWindow(WebView view, boolean dialog, boolean gesture, Message message) {
                    if (!gesture) return false;
                    WebView popup = new WebView(MainActivity.this);
                    popup.setWebViewClient(new WebViewClient() {
                        @Override public void onPageStarted(WebView child, String url, android.graphics.Bitmap icon) {
                            child.stopLoading(); openExternal(Uri.parse(url)); child.destroy();
                        }
                    });
                    ((WebView.WebViewTransport) message.obj).setWebView(popup); message.sendToTarget(); return true;
                }
            });
            webView.setWebViewClient(new WebViewClient() {
                @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                    if (handleNativeAction(request.getUrl())) return true;
                    String target = request.getUrl().toString();
                    if (target.equals(service.url()) || target.startsWith(service.url() + "/")) return false;
                    openExternal(request.getUrl()); return true;
                }
                @Override public void onPageStarted(WebView view, String url, android.graphics.Bitmap icon) {
                    if (handleNativeAction(Uri.parse(url))) { view.stopLoading(); return; }
                    if (url.equals(service.url()) || url.startsWith(service.url() + "/")) return;
                    view.stopLoading(); openExternal(Uri.parse(url)); view.loadUrl(service.url());
                }
            });
            CookieManager cookies = CookieManager.getInstance();
            cookies.setAcceptCookie(true); cookies.setAcceptThirdPartyCookies(webView, false);
            cookies.setCookie(service.url(), service.cookie(), value -> webView.loadUrl(service.url()));
        }
        nativeView.showWeb(webView);
        webView.loadUrl(service.url() + (path.startsWith("/") ? path : "/" + path));
    }

    private boolean handleNativeAction(Uri target) {
        if (!"otobanana-app".equals(target.getScheme())) return false;
        // A web page may trigger native actions only from this authenticated UI.
        String current = webView != null ? webView.getUrl() : null;
        if (service == null || current == null || !current.startsWith(service.url() + "/")) return true;
        if ("google-login".equals(target.getHost())) startGoogleLogin();
        else if ("import-credential".equals(target.getHost())) openCredentialPicker();
        else if ("pair-login".equals(target.getHost())) {
            if (loginBusy) return true;
            setRequestedOrientation(ActivityInfo.SCREEN_ORIENTATION_PORTRAIT);
            new IntentIntegrator(this).setCaptureActivity(PortraitCaptureActivity.class)
                    .setDesiredBarcodeFormats(IntentIntegrator.QR_CODE)
                    .setPrompt("扫描电脑账号设置中的登录二维码")
                    .setBeepEnabled(false).setOrientationLocked(true).initiateScan();
        }
        return true;
    }

    private void openCredentialPicker() {
        Intent pick = new Intent(Intent.ACTION_OPEN_DOCUMENT)
                .addCategory(Intent.CATEGORY_OPENABLE)
                .setType("text/plain");
        try { startActivityForResult(pick, 3); }
        catch (ActivityNotFoundException | SecurityException ignored) {
            Toast.makeText(this, "Cannot open file picker", Toast.LENGTH_LONG).show();
        }
    }

    private void loadCredentialText(Uri uri) {
        try (InputStream input = getContentResolver().openInputStream(uri);
             ByteArrayOutputStream output = new ByteArrayOutputStream()) {
            if (input == null) throw new java.io.IOException("empty stream");
            byte[] buffer = new byte[2048];
            int total = 0;
            int count;
            while ((count = input.read(buffer)) != -1) {
                total += count;
                if (total > 16384) throw new java.io.IOException("file too large");
                output.write(buffer, 0, count);
            }
            String credentials = new String(output.toByteArray(), StandardCharsets.UTF_8);
            if (isDestroyed()) return;
            importCredentials(credentials);
        } catch (Exception ignored) {
            Toast.makeText(this, "读取失败，请选择登录凭证 TXT 文件", Toast.LENGTH_LONG).show();
        }
    }

    private boolean acceptCredentials(String text) {
        PyObject result = Python.getInstance().getModule("android_runtime").callAttr("accept_credentials", text);
        return result.get("ok").toBoolean();
    }
    private void notifyAccount(boolean ok, String message) {
        runOnUiThread(() -> {
            loginBusy = false;
            if (isDestroyed()) return;
            Toast.makeText(this, message, Toast.LENGTH_LONG).show();
            if (nativeView != null) nativeView.setAccountConnected(ok);
            if (webView != null) webView.evaluateJavascript("window.dispatchEvent(new CustomEvent('otobanana-auth-changed',{detail:{ok:"
                    + ok + ",message:" + JSONObject.quote(message) + "}}))", null);
        });
    }
    private void importCredentials(String text) {
        if (loginBusy) return;
        loginBusy = true;
        Toast.makeText(this, "正在验证账号…", Toast.LENGTH_SHORT).show();
        new Thread(() -> {
            boolean ok = false;
            try { ok = acceptCredentials(text); } catch (Exception ignored) {}
            notifyAccount(ok, ok ? "账号已连接" : "验证失败，请检查网络和登录文件；原有账号已保留");
        }, "credential-import").start();
    }
    private void startPairing(String qr) {
        if (loginBusy) return;
        final PairingClient client;
        try { client = new PairingClient(qr); }
        catch (Exception ignored) { Toast.makeText(this, "二维码格式不正确，请扫描电脑账号设置中的二维码", Toast.LENGTH_LONG).show(); return; }
        loginBusy = true;
        final AtomicBoolean cancelled = new AtomicBoolean(false);
        pairingCancelled = cancelled;
        final AlertDialog dialog = new AlertDialog.Builder(this).setTitle("连接电脑账号")
                .setMessage("正在建立加密配对连接…").setCancelable(false)
                .setNegativeButton("取消", (d, which) -> {
                    cancelled.set(true);
                    new Thread(() -> { try { Python.getInstance().getModule("android_runtime").callAttr("cancel_login"); } catch (Exception ignored) {} }, "cancel-pairing").start();
                }).create();
        dialog.show();
        new Thread(() -> {
            boolean ok = false;
            String failure = "配对未完成，请确认电脑二维码仍在有效期内";
            try {
                JSONObject credentials = client.receive(Build.MODEL, cancelled, message -> runOnUiThread(() -> {
                    if (!isDestroyed() && dialog.isShowing()) dialog.setMessage(message);
                }));
                if (!cancelled.get()) {
                    ok = acceptCredentials(credentials.toString());
                    if (ok) client.complete(Build.MODEL);
                }
            } catch (Exception error) {
                failure = pairingFailureMessage(error);
            }
            final boolean connected = ok;
            final String resultMessage = failure;
            runOnUiThread(() -> {
                if (!isDestroyed()) dialog.dismiss();
                pairingCancelled = null;
                notifyAccount(connected, connected ? "账号已连接，手机可独立使用" : cancelled.get() ? "配对已取消" : resultMessage);
            });
        }, "account-pairing").start();
    }

    private String pairingFailureMessage(Exception error) {
        String type = error.getClass().getSimpleName();
        if (type.contains("SSL") || type.contains("Certificate")) return "电脑证书校验失败，请重新生成二维码后再扫";
        if (type.contains("Timeout")) return "连接电脑超时，请确认手机和电脑在同一 Wi-Fi";
        if (type.contains("Connect") || type.contains("UnknownHost") || type.contains("NoRoute")) return "无法连接电脑，请确认局域网地址和防火墙允许配对";
        if (type.contains("Interrupted")) return "配对已取消";
        if (type.contains("IOException")) return "电脑配对服务拒绝了请求，请重新生成二维码并在电脑确认配对码";
        return "二维码配对失败，请重新生成二维码后重试";
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        captureCallback(intent);
        finishPendingLogin();
    }

    private void captureCallback(Intent intent) {
        Uri uri = intent.getData();
        if (uri != null && "https".equals(uri.getScheme()) && "otobanana.com".equals(uri.getHost())
                && "/general/auth/google/".equals(uri.getPath())) {
            String state = uri.getQueryParameter("state");
            if (state != null && state.startsWith("otobanana_app_")) pendingCallback = uri.toString();
        }
        intent.setData(null); // Never retain authorization codes in the Activity intent.
    }

    private boolean callbackLinksAllowed() {
        if (Build.VERSION.SDK_INT < 31) return true;
        try {
            DomainVerificationUserState state = getSystemService(DomainVerificationManager.class)
                    .getDomainVerificationUserState(getPackageName());
            Integer hostState = state != null ? state.getHostToStateMap().get("otobanana.com") : null;
            return state != null && state.isLinkHandlingAllowed() && hostState != null
                    && hostState != DomainVerificationUserState.DOMAIN_STATE_NONE;
        } catch (Exception ignored) { return false; }
    }

    private void startGoogleLogin() {
        if (service == null || service.url() == null || loginBusy) return;
        if (!callbackLinksAllowed()) {
            new AlertDialog.Builder(this).setTitle("允许接收登录回调")
                    .setMessage("请在下一页开启“打开支持的链接”，并添加或勾选 otobanana.com，然后返回应用。应用只处理 Google 登录回调；仅接受本次登录的一次性校验。")
                    .setPositiveButton("去设置", (dialog, which) -> {
                        waitingForLinkSetup = true;
                        try {
                            startActivity(new Intent(Settings.ACTION_APP_OPEN_BY_DEFAULT_SETTINGS,
                                    Uri.parse("package:" + getPackageName())));
                        } catch (ActivityNotFoundException ignored) {
                            startActivity(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                                    Uri.parse("package:" + getPackageName())));
                        }
                    }).setNegativeButton("取消", null).show();
            return;
        }
        loginBusy = true;
        Toast.makeText(this, "正在打开 Google 授权，完成后将返回本应用", Toast.LENGTH_LONG).show();
        new Thread(() -> {
            try {
                String authorize = Python.getInstance().getModule("android_runtime")
                        .callAttr("begin_google").toString();
                runOnUiThread(() -> {
                    loginBusy = false;
                    if (isDestroyed()) return;
                    try { authBrowser.open(Uri.parse(authorize)); }
                    catch (Exception ignored) {
                        Toast.makeText(this, "无法打开浏览器授权，请检查默认浏览器设置", Toast.LENGTH_LONG).show();
                    }
                });
            } catch (Exception failure) {
                runOnUiThread(() -> { loginBusy = false; Toast.makeText(this,
                        "无法启动登录，请检查本地存储后重试", Toast.LENGTH_LONG).show(); });
            }
        }, "google-authorize").start();
    }

    @Override protected void onResume() {
        super.onResume();
        if (waitingForLinkSetup) {
            waitingForLinkSetup = false;
            if (callbackLinksAllowed()) startGoogleLogin();
            else Toast.makeText(this, "尚未允许登录回调，请在账号设置重试 Google 登录", Toast.LENGTH_LONG).show();
        }
    }

    private void finishPendingLogin() {
        if (pendingCallback == null || service == null || service.url() == null || webView == null || callbackBusy) return;
        String callback = pendingCallback;
        pendingCallback = null;
        loginBusy = true;
        callbackBusy = true;
        Toast.makeText(this, "正在验证 Google 登录…", Toast.LENGTH_LONG).show();
        new Thread(() -> {
            boolean success = false;
            String message = "登录验证失败，请重新登录";
            try {
                PyObject result = Python.getInstance().getModule("android_runtime").callAttr("finish_google", callback);
                success = result.get("ok").toBoolean();
                message = result.get("message").toString();
            } catch (Exception ignored) { /* Never log an authorization code or token. */ }
            final boolean ok = success;
            final String display = message;
            runOnUiThread(() -> {
                loginBusy = false;
                callbackBusy = false;
                pendingCallback = null; // Ignore duplicate intents received during exchange.
                if (isDestroyed()) return;
                Toast.makeText(this, display, Toast.LENGTH_LONG).show();
                webView.loadUrl(service.url() + "/settings?google_result=" + (ok ? "success" : "failed"));
            });
        }, "google-callback").start();
    }
    private void openExternal(Uri uri) {
        if (!"https".equals(uri.getScheme()) && !"http".equals(uri.getScheme())) return;
        try { startActivity(new Intent(Intent.ACTION_VIEW, uri)); }
        catch (ActivityNotFoundException ignored) { }
    }
    @Override public boolean onCreateOptionsMenu(Menu menu) {
        menu.add(0, 1, 0, "导出已下载作品"); menu.add(0, 2, 1, "账号设置"); return true;
    }
    @Override public boolean onOptionsItemSelected(MenuItem item) {
        if (item.getItemId() == 1) {
            startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE)
                    .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION
                            | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION), 2);
            return true;
        }
        if (item.getItemId() == 2) {
            if (webView != null && service != null) webView.loadUrl(service.url() + "/settings");
            return true;
        }
        return super.onOptionsItemSelected(item);
    }
    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        IntentResult scan = IntentIntegrator.parseActivityResult(request, result, data);
        if (scan != null) {
            if (scan.getContents() != null) startPairing(scan.getContents());
            return;
        }
        if (request == 3 && result == RESULT_OK && data != null && data.getData() != null) {
            loadCredentialText(data.getData());
            return;
        }
        if (request == 2 && result == RESULT_OK && data != null && data.getData() != null) {
            Uri directory = data.getData();
            if ((data.getFlags() & Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION) != 0) {
                try {
                    getContentResolver().takePersistableUriPermission(directory,
                            data.getFlags() & (Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION));
                } catch (SecurityException ignored) { /* Current Activity grant still allows export. */ }
            }
            Toast.makeText(this, "正在按作者导出，完成后会提示", Toast.LENGTH_LONG).show();
            new Thread(() -> {
                try {
                    int count = DocumentExport.export(this, directory);
                    runOnUiThread(() -> Toast.makeText(this, "已导出并核验 " + count + " 个作品", Toast.LENGTH_LONG).show());
                } catch (Exception failure) {
                    runOnUiThread(() -> Toast.makeText(this, "导出失败，原始文件已保留，可重新导出", Toast.LENGTH_LONG).show());
                }
            }, "export-downloads").start();
        }
    }
    @Override public void onBackPressed() {
        if (webView != null) {
            if (webView.canGoBack()) webView.goBack();
            else if (nativeView != null) nativeView.showHome(service != null && service.accountConnected());
            else super.onBackPressed();
        } else super.onBackPressed();
    }
    @Override protected void onDestroy() {
        if (pairingCancelled != null) pairingCancelled.set(true);
        if (authBrowser != null) authBrowser.close();
        if (service != null) service.detach();
        if (bound) unbindService(connection);
        if (webView != null) webView.destroy();
        super.onDestroy();
    }
}
