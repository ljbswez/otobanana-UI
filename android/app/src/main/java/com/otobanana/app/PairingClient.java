package com.otobanana.app;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.IOException;
import java.net.Proxy;
import java.net.URI;
import java.net.URL;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.Consumer;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLContext;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509TrustManager;
import org.json.JSONObject;

/** A QR pins one temporary LAN certificate. No global TLS policy is changed. */
public final class PairingClient {
    static final class Rejected extends IOException {
        final int status;
        Rejected(int status) { this.status = status; }
    }
    private final String base, session, secret, nonce;
    private final SSLContext context;

    public PairingClient(String qr) throws Exception {
        if (qr == null || qr.length() > 2048) throw new IllegalArgumentException();
        URI uri = new URI(qr);
        if (!"otobanana-app".equals(uri.getScheme()) || !"pair".equals(uri.getHost())
                || uri.getFragment() != null || uri.getUserInfo() != null || !"".equals(uri.getPath())) throw new IllegalArgumentException();
        Map<String, String> values = new HashMap<>();
        for (String part : uri.getRawQuery().split("&")) {
            String[] item = part.split("=", 2);
            if (item.length != 2) throw new IllegalArgumentException();
            String key = URLDecoder.decode(item[0], "UTF-8");
            if (values.put(key, URLDecoder.decode(item[1], "UTF-8")) != null) throw new IllegalArgumentException();
        }
        if (!"1".equals(values.get("version"))) throw new IllegalArgumentException();
        URL target = new URL(values.get("url"));
        if (!"https".equals(target.getProtocol()) || target.getUserInfo() != null || target.getRef() != null
                || target.getQuery() != null || !(target.getPath().isEmpty() || "/".equals(target.getPath()))
                || target.getPort() < 1024 || target.getPort() > 65535 || !privateIPv4(target.getHost())) throw new IllegalArgumentException();
        base = "https://" + target.getHost() + ":" + target.getPort();
        session = values.getOrDefault("session", ""); secret = values.getOrDefault("secret", "");
        String fingerprint = values.getOrDefault("fingerprint", "");
        if (!session.matches("[A-Za-z0-9_-]{24}") || !secret.matches("[A-Za-z0-9_-]{43}") || !fingerprint.matches("[a-f0-9]{64}")) throw new IllegalArgumentException();
        final byte[] expected = fromHex(fingerprint);
        X509TrustManager pin = new X509TrustManager() {
            @Override public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
            @Override public void checkClientTrusted(X509Certificate[] chain, String authType) throws CertificateException { throw new CertificateException(); }
            @Override public void checkServerTrusted(X509Certificate[] chain, String authType) throws CertificateException {
                try {
                    if (chain == null || chain.length != 1) throw new CertificateException();
                    chain[0].checkValidity();
                    if (!MessageDigest.isEqual(expected, MessageDigest.getInstance("SHA-256").digest(chain[0].getEncoded()))) throw new CertificateException();
                } catch (Exception error) { throw new CertificateException("Pairing certificate mismatch"); }
            }
        };
        context = SSLContext.getInstance("TLS");
        context.init(null, new TrustManager[]{pin}, new SecureRandom());
        byte[] random = new byte[32]; new SecureRandom().nextBytes(random); nonce = hex(random);
    }

    static boolean privateIPv4(String value) {
        if (!value.matches("(?:0|[1-9][0-9]{0,2})(?:\\.(?:0|[1-9][0-9]{0,2})){3}")) return false;
        String[] parts = value.split("\\."); int[] n = new int[4];
        for (int i = 0; i < 4; i++) { n[i] = Integer.parseInt(parts[i]); if (n[i] > 255) return false; }
        return n[0] == 10 || (n[0] == 172 && n[1] >= 16 && n[1] <= 31) || (n[0] == 192 && n[1] == 168);
    }
    private static byte[] fromHex(String value) {
        byte[] bytes = new byte[value.length() / 2];
        for (int i = 0; i < bytes.length; i++) bytes[i] = (byte) Integer.parseInt(value.substring(i * 2, i * 2 + 2), 16);
        return bytes;
    }
    private static String hex(byte[] value) {
        StringBuilder out = new StringBuilder(); for (byte b : value) out.append(String.format(java.util.Locale.ROOT, "%02x", b & 255)); return out.toString();
    }
    private JSONObject post(String path, String device) throws Exception {
        HttpsURLConnection connection = (HttpsURLConnection) new URL(base + path).openConnection(Proxy.NO_PROXY);
        // The default hostname verifier remains enabled and checks the certificate IP SAN.
        connection.setSSLSocketFactory(context.getSocketFactory());
        connection.setConnectTimeout(6000); connection.setReadTimeout(10000);
        connection.setInstanceFollowRedirects(false); connection.setUseCaches(false);
        connection.setRequestMethod("POST"); connection.setDoOutput(true);
        connection.setRequestProperty("Authorization", "Pair " + secret);
        connection.setRequestProperty("Content-Type", "application/json; charset=utf-8");
        byte[] body = new JSONObject().put("session", session).put("device_nonce", nonce).put("device_name", device).toString().getBytes(StandardCharsets.UTF_8);
        connection.setFixedLengthStreamingMode(body.length);
        try {
            try (java.io.OutputStream output = connection.getOutputStream()) { output.write(body); }
            int status = connection.getResponseCode();
            if (status != 200 && status != 202) throw new Rejected(status);
            try (InputStream input = connection.getInputStream(); ByteArrayOutputStream output = new ByteArrayOutputStream()) {
                byte[] buffer = new byte[2048]; int count;
                while ((count = input.read(buffer)) != -1) {
                    if (output.size() + count > 32768) throw new java.io.IOException("Invalid pairing response");
                    output.write(buffer, 0, count);
                }
                return new JSONObject(new String(output.toByteArray(), StandardCharsets.UTF_8));
            }
        } finally { connection.disconnect(); }
    }
    public JSONObject receive(String device, AtomicBoolean cancelled, Consumer<String> progress) throws Exception {
        JSONObject registration = post("/pair/request", device);
        String code = registration.optString("code");
        if (!code.matches("[0-9]{6}")) throw new java.io.IOException("Invalid pairing code");
        progress.accept("配对码：" + code + "\n请核对电脑上的配对码，并在电脑点击确认。");
        long deadline = System.nanoTime() + 120_000_000_000L;
        while (!cancelled.get() && System.nanoTime() < deadline) {
            JSONObject result = post("/pair/claim", device);
            if (result.has("credentials")) {
                if (cancelled.get()) throw new InterruptedException();
                return result.getJSONObject("credentials");
            }
            Thread.sleep(1000);
        }
        if (cancelled.get()) throw new InterruptedException();
        throw new Rejected(410);
    }
    public void complete(String device) { try { post("/pair/complete", device); } catch (Exception ignored) {} }
}
