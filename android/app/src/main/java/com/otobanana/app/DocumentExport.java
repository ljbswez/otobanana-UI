package com.otobanana.app;

import android.content.Context;
import android.database.Cursor;
import android.net.Uri;
import android.provider.DocumentsContract;
import java.io.*;
import java.security.MessageDigest;
import java.util.Arrays;

/** SAF is a document API, not a filesystem path. Partial files stay private. */
final class DocumentExport {
    static synchronized int export(Context context, Uri tree) throws Exception {
        File external = context.getExternalFilesDir(null);
        File root = new File(external != null ? external : context.getFilesDir(), "AAA_water");
        Uri parent = DocumentsContract.buildDocumentUriUsingTree(tree, DocumentsContract.getTreeDocumentId(tree));
        int count = 0;
        File[] authors = root.listFiles(File::isDirectory);
        if (authors == null) return 0;
        for (File author : authors) {
            Uri folder = child(context, tree, parent, author.getName(), DocumentsContract.Document.MIME_TYPE_DIR);
            File[] files = author.listFiles(f -> f.isFile() && f.length() > 0 && !f.getName().endsWith(".part"));
            if (files == null) continue;
            for (File file : files) {
                byte[] expected;
                try (InputStream input = new FileInputStream(file)) { expected = hash(input); }
                Uri target = child(context, tree, folder, file.getName(), "application/octet-stream");
                byte[] existing;
                try (InputStream input = context.getContentResolver().openInputStream(target)) { existing = hash(input); }
                // Preserve a user's different file with the same name.
                if (!Arrays.equals(expected, existing) && !Arrays.equals(existing, emptyHash())) {
                    StringBuilder suffix = new StringBuilder();
                    for (int i = 0; i < 6; i++) suffix.append(String.format("%02x", expected[i] & 255));
                    String name = file.getName();
                    int dot = name.lastIndexOf('.');
                    String unique = (dot > 0 ? name.substring(0, dot) : name) + "_" + suffix
                            + (dot > 0 ? name.substring(dot) : "");
                    target = child(context, tree, folder, unique, "application/octet-stream");
                    try (InputStream input = context.getContentResolver().openInputStream(target)) { existing = hash(input); }
                    if (!Arrays.equals(expected, existing) && !Arrays.equals(existing, emptyHash())) {
                        throw new IOException("Conflicting export document");
                    }
                }
                if (!Arrays.equals(expected, existing)) {
                    try (InputStream input = new FileInputStream(file);
                         OutputStream output = context.getContentResolver().openOutputStream(target, "wt")) {
                        if (output == null) throw new IOException("Cannot write document");
                        byte[] buffer = new byte[262144]; int size;
                        while ((size = input.read(buffer)) != -1) output.write(buffer, 0, size);
                    }
                    try (InputStream input = context.getContentResolver().openInputStream(target)) {
                        if (!Arrays.equals(expected, hash(input))) throw new IOException("Export verification failed");
                    }
                }
                count++;
            }
        }
        return count;
    }
    private static byte[] hash(InputStream input) throws Exception {
        if (input == null) throw new IOException("Cannot read document");
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        byte[] buffer = new byte[262144]; int size;
        while ((size = input.read(buffer)) != -1) digest.update(buffer, 0, size);
        return digest.digest();
    }
    private static byte[] emptyHash() throws Exception {
        return MessageDigest.getInstance("SHA-256").digest();
    }
    private static Uri child(Context context, Uri tree, Uri parent, String name, String mime) throws Exception {
        Uri children = DocumentsContract.buildChildDocumentsUriUsingTree(tree, DocumentsContract.getDocumentId(parent));
        try (Cursor cursor = context.getContentResolver().query(children,
                new String[]{DocumentsContract.Document.COLUMN_DOCUMENT_ID,
                        DocumentsContract.Document.COLUMN_DISPLAY_NAME, DocumentsContract.Document.COLUMN_MIME_TYPE},
                null, null, null)) {
            if (cursor == null) throw new IOException("Cannot list documents");
            while (cursor.moveToNext()) {
                if (name.equals(cursor.getString(1))) {
                    if (DocumentsContract.Document.MIME_TYPE_DIR.equals(mime)
                            != DocumentsContract.Document.MIME_TYPE_DIR.equals(cursor.getString(2))) {
                        throw new IOException("Conflicting document type");
                    }
                    return DocumentsContract.buildDocumentUriUsingTree(tree, cursor.getString(0));
                }
            }
        }
        Uri created = DocumentsContract.createDocument(context.getContentResolver(), parent, mime, name);
        if (created == null) throw new IOException("Cannot create document");
        return created;
    }
}
