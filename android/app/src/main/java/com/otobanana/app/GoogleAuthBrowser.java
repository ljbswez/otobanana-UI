package com.otobanana.app;

import android.app.Activity;
import android.content.*;
import android.content.pm.ResolveInfo;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.widget.Toast;
import androidx.browser.customtabs.*;

/** System-owned browser authorization. No access to Google cookies or page JS. */
final class GoogleAuthBrowser {
    private final Activity activity;
    private CustomTabsServiceConnection connection;
    private boolean bound, launched;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private Runnable timeout;

    GoogleAuthBrowser(Activity activity) { this.activity = activity; }

    void open(Uri authorize) {
        close();
        launched = false;
        String browser = CustomTabsClient.getPackageName(activity, null);
        if (browser == null) {
            openBrowserOnly(authorize, null);
            return;
        }
        connection = new CustomTabsServiceConnection() {
            @Override public void onCustomTabsServiceConnected(ComponentName name, CustomTabsClient client) {
                if (connection != this || launched || activity.isDestroyed()) return;
                client.warmup(0);
                CustomTabsSession session = client.newSession(new CustomTabsCallback());
                launch(authorize, browser, session);
            }
            @Override public void onServiceDisconnected(ComponentName name) { }
        };
        bound = CustomTabsClient.bindCustomTabsService(activity, browser, connection);
        if (!bound) launch(authorize, browser, null);
        else {
            timeout = () -> { if (!launched && !activity.isDestroyed()) launch(authorize, browser, null); };
            handler.postDelayed(timeout, 2000);
        }
    }

    private void launch(Uri authorize, String browser, CustomTabsSession session) {
        if (launched || activity.isDestroyed()) return;
        launched = true;
        if (timeout != null) handler.removeCallbacks(timeout);
        CustomTabsIntent tab = new CustomTabsIntent.Builder(session).setShowTitle(true).build();
        // Pin the browser handling the authorization request. Only the eventual
        // registered callback is delegated back to our Activity.
        tab.intent.setPackage(browser);
        tab.intent.putExtra(Intent.EXTRA_REFERRER, Uri.parse("android-app://" + activity.getPackageName()));
        try {
            tab.launchUrl(activity, authorize);
        } catch (ActivityNotFoundException | SecurityException failure) {
            openBrowserOnly(authorize, browser);
        }
    }

    private void openBrowserOnly(Uri target, String preferred) {
        String browser = preferred;
        if (browser == null) {
            // Resolve a normal website URL, not the callback this app handles.
            Intent probe = new Intent(Intent.ACTION_VIEW, Uri.parse("https://example.com/"))
                    .addCategory(Intent.CATEGORY_BROWSABLE);
            ResolveInfo resolved = activity.getPackageManager().resolveActivity(probe, 0);
            if (resolved != null && resolved.activityInfo != null) browser = resolved.activityInfo.packageName;
        }
        if (browser == null || browser.equals(activity.getPackageName()) || browser.equals("android")
                || browser.equals("com.android.intentresolver")) {
            Toast.makeText(activity, "请先在系统设置中选择默认浏览器，再继续登录", Toast.LENGTH_LONG).show();
            return;
        }
        try {
            // An explicit package prevents the website's callback bouncing back
            // to this app through the system link resolver.
            activity.startActivity(new Intent(Intent.ACTION_VIEW, target)
                    .addCategory(Intent.CATEGORY_BROWSABLE).setPackage(browser));
        } catch (ActivityNotFoundException | SecurityException ignored) {
            Toast.makeText(activity, "无法打开授权浏览器，请检查默认浏览器设置", Toast.LENGTH_LONG).show();
        }
    }

    void close() {
        if (timeout != null) handler.removeCallbacks(timeout);
        if (bound && connection != null) activity.unbindService(connection);
        bound = false;
        connection = null;
    }
}
