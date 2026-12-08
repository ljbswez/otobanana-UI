package com.otobanana.app;

import android.app.*;
import android.content.Intent;
import android.content.res.AssetManager;
import android.os.*;
import android.util.Base64;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;
import java.io.*;
import java.security.SecureRandom;

/** Owns the Python runtime independently of Activity recreation. */
public class LocalService extends Service {
    public final class LocalBinder extends Binder { LocalService service() { return LocalService.this; } }
    private final LocalBinder binder = new LocalBinder();
    private final Handler handler = new Handler(Looper.getMainLooper());
    private String url, error, secret;
    private java.util.function.Consumer<LocalService> listener;
    public String url() { return url; }
    public String error() { return error; }
    public String cookie() { return "otobanana_local=" + secret + "; Path=/; HttpOnly; SameSite=Strict"; }
    public boolean accountConnected() {
        try { return Python.getInstance().getModule("preview").callAttr("_has_v3_session").toBoolean(); }
        catch (Exception ignored) { return false; }
    }
    public void whenReady(java.util.function.Consumer<LocalService> callback) {
        listener = callback;
        if (url != null || error != null) callback.accept(this);
    }
    public void detach() { listener = null; }

    @Override public void onCreate() {
        super.onCreate();
        NotificationManager manager = getSystemService(NotificationManager.class);
        if (Build.VERSION.SDK_INT >= 26) manager.createNotificationChannel(
                new NotificationChannel("downloads", "本地下载服务", NotificationManager.IMPORTANCE_LOW));
        PendingIntent pending = PendingIntent.getActivity(this, 0, new Intent(this, MainActivity.class),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        Notification.Builder notice = Build.VERSION.SDK_INT >= 26
                ? new Notification.Builder(this, "downloads") : new Notification.Builder(this);
        startForeground(1, notice.setSmallIcon(R.drawable.ic_launcher)
                .setContentTitle("OTOBANANA 本地服务").setContentText("下载按顺序保存；点击返回应用")
                .setContentIntent(pending).setOngoing(true).build());
        new Thread(() -> {
            String stage = "资源解包";
            try {
                File site = new File(getFilesDir(), "site");
                copyAssets(getAssets(), "site", site);
                File external = getExternalFilesDir(null);
                File downloads = new File(external != null ? external : getFilesDir(), "AAA_water");
                byte[] random = new byte[32]; new SecureRandom().nextBytes(random);
                secret = Base64.encodeToString(random, Base64.NO_WRAP | Base64.URL_SAFE);
                stage = "Python 初始化";
                if (!Python.isStarted()) Python.start(new AndroidPlatform(this));
                stage = "本地服务启动";
                int port = Python.getInstance().getModule("android_runtime").callAttr("start",
                        site.getAbsolutePath(), downloads.getAbsolutePath(),
                        new File(getFilesDir(), "session.dat").getAbsolutePath(), secret,
                        new CredentialCipher()).toInt();
                handler.post(() -> { url = "http://127.0.0.1:" + port; notifyReady(); });
            } catch (Exception failure) {
                // Exception details may contain credentials: never log them.
                String code = stage + " / " + failure.getClass().getSimpleName();
                handler.post(() -> { error = "启动失败（" + code + "），请关闭应用后重试。"; notifyReady(); });
            }
        }, "python-bootstrap").start();
    }
    private void notifyReady() { if (listener != null) listener.accept(this); }
    private static void copyAssets(AssetManager assets, String path, File destination) throws IOException {
        String[] children = assets.list(path);
        if (children != null && children.length > 0) {
            if (!destination.isDirectory() && !destination.mkdirs()) throw new IOException("Create site directory");
            for (String child : children) copyAssets(assets, path + "/" + child, new File(destination, child));
        } else {
            try (InputStream input = assets.open(path); OutputStream output = new FileOutputStream(destination)) {
                byte[] buffer = new byte[65536]; int length;
                while ((length = input.read(buffer)) != -1) output.write(buffer, 0, length);
            }
        }
    }
    @Override public IBinder onBind(Intent intent) { return binder; }
    @Override public int onStartCommand(Intent intent, int flags, int startId) { return START_NOT_STICKY; }
    // Called by Android 15+ after the dataSync time limit (compile SDK 34 has no declaration).
    public void onTimeout(int startId, int fgsType) { stopSelf(); }
}
