# Android 2.4.0

[下载签名安装包](Otobanana-Android-2.4.0.apk) · [SHA-256 校验值](SHA256SUMS.txt)

- applicationId：`com.otobanana.app`
- versionName：`2.4.0`；versionCode：`15`
- Android 7.0 / API 24 及以上；arm64-v8a、x86_64
- 沿用原发布签名，可覆盖安装 2.2.0 及更早的同签名版本。
- 包含发现页和搜索分页 HTTP 410 自动恢复、新版 Cookie 会话、扫码配对和凭证文件自动导入。
- 扫码使用独立的竖屏 Activity，配对失败会显示二维码、局域网或证书阶段提示。

签名证书 SHA-256：

```text
a321fd9b4b9098495d7d47267f289dacc8f16e3374250b7514c6ab4debd0632f
```

已完成 release 构建、签名和包内容检查，32 项 Python 离线测试及 13 项前端测试通过。
未进行手机实机验证。安装与登录步骤见 [Android 使用说明](../../android/README.md)。
