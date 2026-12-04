# 2.3.1：推荐翻页过期恢复

发现页热门推荐使用原站临时推荐快照。快照过期后，携带旧 cursor 的
`GET /api/voiceposts` 返回 HTTP 410，错误代码为 `recommendation_expired`，
原站提示为 `The recommendation has expired. Reload the first page.`。
2.3.0 将该情况包装为普通 502 错误，重试时继续提交旧 cursor，导致持续失败。

2.3.1 保留原站过期错误代码，在发现页和两种搜索模式中自动重新请求第一页，
成功后替换旧作品列表和分页状态，保留分类、搜索词及屏蔽女性向设置。
每次操作最多恢复一次；恢复失败时保留现有列表，并显示实际错误。
无关的 410、认证或网络错误不会触发此恢复。

本版本基于 2.3.0，保留新版 Cookie 登录、内置登录窗口等已有功能。
使用 PyInstaller 重新打包后运行 `dist/OtobananaApp.exe`。
关闭旧实例后启动新版；浏览器左上角应显示 v2.3.1。

验证：21 项 Python 后端及路由测试、13 项前端状态测试通过。
另使用原站真实过期游标确认返回 `410 / recommendation_expired`，
移除过期游标后可正常获取第一页。
