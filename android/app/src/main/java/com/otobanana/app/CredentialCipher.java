package com.otobanana.app;

import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import java.nio.ByteBuffer;
import java.security.KeyStore;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/** Credentials use a non-exportable Android Keystore key. */
public final class CredentialCipher {
    private synchronized SecretKey key() throws Exception {
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        String alias = "otobanana.session.v1";
        if (!store.containsAlias(alias)) {
            KeyGenerator generator = KeyGenerator.getInstance("AES", "AndroidKeyStore");
            generator.init(new KeyGenParameterSpec.Builder(alias,
                    KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                    .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                    .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build());
            generator.generateKey();
        }
        return (SecretKey) store.getKey(alias, null);
    }
    public String encrypt(String plainBase64) throws Exception {
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.ENCRYPT_MODE, key());
        byte[] encrypted = cipher.doFinal(Base64.decode(plainBase64, Base64.NO_WRAP));
        byte[] iv = cipher.getIV();
        return Base64.encodeToString(ByteBuffer.allocate(1 + iv.length + encrypted.length)
                .put((byte) iv.length).put(iv).put(encrypted).array(), Base64.NO_WRAP);
    }
    public String decrypt(String encryptedBase64) throws Exception {
        ByteBuffer buffer = ByteBuffer.wrap(Base64.decode(encryptedBase64, Base64.NO_WRAP));
        int size = buffer.get() & 255;
        if (size != 12 || buffer.remaining() <= size) throw new SecurityException("Invalid session");
        byte[] iv = new byte[size]; buffer.get(iv);
        byte[] encrypted = new byte[buffer.remaining()]; buffer.get(encrypted);
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE, key(), new GCMParameterSpec(128, iv));
        return Base64.encodeToString(cipher.doFinal(encrypted), Base64.NO_WRAP);
    }
}
