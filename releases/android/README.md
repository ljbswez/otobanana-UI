# Android 2.4.1

[下载签名安装包](Otobanana-Android-2.4.1.apk) · [SHA-256 校验值](SHA256SUMS.txt)

- applicationId：`com.otobanana.app`
- 版本 `2.4.1`，versionCode `16`
- Android 7.0 / API 24 及以上；arm64-v8a、x86_64
- 沿用原发布签名，可覆盖安装 2.2.0 及更早的同签名版本。
- 包含发现页和搜索分页 HTTP 410 自动恢复、新版 Cookie 会话、扫码配对和凭证文件自动导入。
- 移除系统默认标题栏，将作品导出入口移到设置。
- 修复 Android 读取登录验证结果时的空指针错误。相机扫码与图片识别均使用同一个配对流程。

签名证书 SHA-256：

```text
a321fd9b4b9098495d7d47267f289dacc8f16e3374250b7514c6ab4debd0632f
```

32 项 Python 离线测试通过。已在 Android 14 真机验证竖屏扫码、电脑确认、原站会话验证和配对完成，并检查发现页与设置页的标题栏。[Android 使用说明](../../android/README.md)
