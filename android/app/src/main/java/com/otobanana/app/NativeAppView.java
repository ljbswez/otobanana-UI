package com.otobanana.app;

import android.content.Context;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Space;
import android.widget.TextView;

/** Native Android shell. Web content is optional and sits inside the app shell. */
public final class NativeAppView extends FrameLayout {
    public interface Actions {
        void scan();
        void readQrImage();
        void importFile();
        void exportFiles();
        void explore();
        void downloads();
        void settings();
    }

    private static final int BG = Color.rgb(15, 17, 22);
    private static final int CARD = Color.rgb(27, 30, 38);
    private static final int CARD_SOFT = Color.rgb(36, 39, 48);
    private static final int TEXT = Color.rgb(245, 242, 235);
    private static final int MUTED = Color.rgb(164, 168, 178);
    private static final int GOLD = Color.rgb(232, 187, 106);
    private final Actions actions;
    private final FrameLayout content;
    private final LinearLayout toolbar;
    private final LinearLayout nav;
    private final TextView title;
    private TextView accountLabel;
    private boolean connected;

    public NativeAppView(Context context, Actions actions) {
        super(context);
        this.actions = actions;
        setBackgroundColor(BG);
        LinearLayout shell = new LinearLayout(context);
        shell.setOrientation(LinearLayout.VERTICAL);
        addView(shell, new FrameLayout.LayoutParams(-1, -1));

        toolbar = new LinearLayout(context);
        toolbar.setGravity(Gravity.CENTER_VERTICAL);
        toolbar.setPadding(dp(22), dp(18), dp(22), dp(12));
        title = label("OTOBANANA", 21, TEXT, true);
        toolbar.addView(title, new LinearLayout.LayoutParams(0, dp(42), 1));
        TextView mark = label("◉", 27, GOLD, true);
        mark.setGravity(Gravity.CENTER);
        toolbar.addView(mark, new LinearLayout.LayoutParams(dp(42), dp(42)));
        shell.addView(toolbar, new LinearLayout.LayoutParams(-1, dp(72)));

        content = new FrameLayout(context);
        shell.addView(content, new LinearLayout.LayoutParams(-1, 0, 1));

        nav = new LinearLayout(context);
        nav.setGravity(Gravity.CENTER);
        nav.setPadding(dp(10), dp(8), dp(10), dp(12));
        nav.setBackground(round(CARD, 0, dp(18)));
        nav.addView(navButton("⌂\n首页", v -> showHome(connected)), weight());
        nav.addView(navButton("✦\n发现", v -> actions.explore()), weight());
        nav.addView(navButton("↓\n下载", v -> actions.downloads()), weight());
        nav.addView(navButton("⚙\n设置", v -> actions.settings()), weight());
        shell.addView(nav, new LinearLayout.LayoutParams(-1, dp(72)));
    }

    public void setAccountConnected(boolean value) {
        connected = value;
        if (accountLabel != null) {
            accountLabel.setText(value ? "账号已连接 · 可同步与下载" : "尚未连接账号 · 点击扫码开始");
            accountLabel.setTextColor(value ? GOLD : MUTED);
        }
    }

    public void showHome(boolean value) {
        toolbar.setVisibility(VISIBLE);
        nav.setVisibility(VISIBLE);
        connected = value;
        content.removeAllViews();
        ScrollView scroll = new ScrollView(getContext());
        LinearLayout body = column();
        body.setPadding(dp(20), dp(8), dp(20), dp(24));
        TextView hello = label("你的声音资料库", 27, TEXT, true);
        body.addView(hello, new LinearLayout.LayoutParams(-1, dp(42)));
        body.addView(label("在这里发现、收藏并下载喜欢的作品。", 14, MUTED, false), margin(0, 0, 0, 18));

        LinearLayout account = card();
        account.addView(label("账号状态", 13, MUTED, false), margin(0, 0, 0, 8));
        accountLabel = label(value ? "账号已连接 · 可同步与下载" : "尚未连接账号 · 点击扫码开始", 16, value ? GOLD : MUTED, true);
        account.addView(accountLabel, margin(0, 0, 0, 14));
        TextView scan = button(value ? "重新连接电脑账号" : "扫描二维码连接账号", GOLD, BG);
        scan.setOnClickListener(v -> actions.scan());
        account.addView(scan, new LinearLayout.LayoutParams(-1, dp(48)));
        body.addView(account, margin(0, 0, 0, 14));

        LinearLayout row = new LinearLayout(getContext()); row.setWeightSum(2);
        row.addView(actionCard("✦", "发现作品", "热门、最新和搜索", v -> actions.explore()), weightCard());
        row.addView(actionCard("↓", "下载管理", "查看任务和文件", v -> actions.downloads()), weightCard());
        body.addView(row, margin(0, 0, 0, 14));

        LinearLayout tip = card();
        tip.addView(label("手机端登录", 16, TEXT, true), margin(0, 0, 0, 6));
        tip.addView(label("可扫描电脑二维码，也可以选择登录凭证文件。凭证会在 Android Keystore 中加密保存。", 13, MUTED, false), margin(0, 0, 0, 12));
        TextView importButton = button("选择登录凭证文件", CARD_SOFT, TEXT);
        importButton.setOnClickListener(v -> actions.importFile());
        tip.addView(importButton, new LinearLayout.LayoutParams(-1, dp(46)));
        body.addView(tip, margin(0, 0, 0, 18));
        scroll.addView(body); content.addView(scroll, new FrameLayout.LayoutParams(-1, -1));
    }

    public void showSettings() {
        toolbar.setVisibility(VISIBLE);
        nav.setVisibility(VISIBLE);
        content.removeAllViews();
        LinearLayout body = column(); body.setPadding(dp(20), dp(12), dp(20), dp(24));
        body.addView(label("设置", 28, TEXT, true), margin(0, 0, 0, 18));
        LinearLayout account = card();
        account.addView(label("账号与同步", 13, MUTED, false), margin(0, 0, 0, 8));
        accountLabel = label("", 18, TEXT, true);
        setAccountConnected(connected);
        account.addView(accountLabel, margin(0, 0, 0, 14));
        TextView scan = button("扫描电脑二维码", GOLD, BG); scan.setOnClickListener(v -> actions.scan());
        account.addView(scan, new LinearLayout.LayoutParams(-1, dp(46)));
        addSettingsAction(account, "从图片识别登录二维码", actions::readQrImage);
        addSettingsAction(account, "从文件导入登录状态", actions::importFile);
        body.addView(account, margin(0, 0, 0, 14));
        addSettingsAction(body, "导出已下载作品", actions::exportFiles);
        body.addView(label("应用版本", 13, MUTED, false), margin(0, 0, 0, 5));
        body.addView(label("2.4.1", 16, TEXT, true));
        ScrollView scroll = new ScrollView(getContext());
        scroll.addView(body);
        content.addView(scroll, new FrameLayout.LayoutParams(-1, -1));
    }

    private void addSettingsAction(LinearLayout parent, String text, Runnable action) {
        TextView control = button(text, CARD_SOFT, TEXT);
        control.setMinHeight(dp(46));
        control.setOnClickListener(v -> action.run());
        parent.addView(control, margin(0, 10, 0, 6));
    }

    public void showWeb(View view) {
        // Legacy content pages already provide their own branded header.
        // Keep the native bottom navigation while removing the duplicate top bar.
        toolbar.setVisibility(GONE);
        nav.setVisibility(VISIBLE);
        content.removeAllViews(); content.addView(view, new FrameLayout.LayoutParams(-1, -1));
    }

    private TextView navButton(String text, OnClickListener listener) { TextView v = label(text, 12, MUTED, true); v.setGravity(Gravity.CENTER); v.setOnClickListener(listener); return v; }
    private TextView button(String text, int background, int foreground) { TextView v = label(text, 14, foreground, true); v.setGravity(Gravity.CENTER); v.setBackground(round(background, 0, dp(14))); return v; }
    private LinearLayout actionCard(String icon, String heading, String sub, OnClickListener listener) { LinearLayout c = card(); c.setOnClickListener(listener); c.addView(label(icon, 24, GOLD, true), margin(0, 0, 0, 10)); c.addView(label(heading, 15, TEXT, true), margin(0, 0, 0, 4)); c.addView(label(sub, 12, MUTED, false)); return c; }
    private LinearLayout card() { LinearLayout l = column(); l.setPadding(dp(16), dp(16), dp(16), dp(16)); l.setBackground(round(CARD, 0, dp(18))); l.setElevation(dp(2)); return l; }
    private LinearLayout column() { LinearLayout l = new LinearLayout(getContext()); l.setOrientation(LinearLayout.VERTICAL); return l; }
    private LinearLayout.LayoutParams margin(int l, int t, int r, int b) { LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(-1, -2); p.setMargins(dp(l), dp(t), dp(r), dp(b)); return p; }
    private LinearLayout.LayoutParams weight() { return new LinearLayout.LayoutParams(0, -1, 1); }
    private LinearLayout.LayoutParams weightCard() { LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(0, dp(140), 1); p.setMargins(0, 0, dp(7), 0); return p; }
    private TextView label(String value, int size, int color, boolean bold) { TextView v = new TextView(getContext()); v.setText(value); v.setTextSize(size); v.setTextColor(color); v.setTypeface(Typeface.DEFAULT, bold ? Typeface.BOLD : Typeface.NORMAL); return v; }
    private GradientDrawable round(int color, int stroke, int radius) { GradientDrawable d = new GradientDrawable(); d.setColor(color); d.setCornerRadius(radius); if (stroke != 0) d.setStroke(dp(1), stroke); return d; }
    private int dp(int value) { return (int) (value * getResources().getDisplayMetrics().density + .5f); }
}
