# -*- coding: utf-8 -*-
"""临时测试:验证 extract / get_extension / 单条下载 / 批量下载"""
import os
import sys
import tempfile

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, ".")
import だうんろだ as d

# 1. extract 各种链接
cases = [
    ("https://otobanana.com/deep/cast/abc123", ("cast", "abc123")),
    ("https://otobanana.com/general/cast/xyz", ("cast", "xyz")),
    ("https://otobanana.com/deep/user/a0de4184-75ef-40a8-b912-7d8f78d76188/cast", ("user", "a0de4184-75ef-40a8-b912-7d8f78d76188")),
    ("https://otobanana.com/general/user/a0de4184-75ef-40a8-b912-7d8f78d76188/cast", ("user", "a0de4184-75ef-40a8-b912-7d8f78d76188")),
    ("https://example.com/foo", None),
    ("   https://otobanana.com/deep/cast/abc123   ", ("cast", "abc123")),
]
for link, expected in cases:
    got = d.extract(link)
    status = "OK" if got == expected else f"FAIL (got {got})"
    print(f"extract: {status} | {link}")

# 2. get_extension
assert d.get_extension("https://media.otobanana.com/x/a.mp3") == "mp3"
assert d.get_extension("https://media.otobanana.com/x/a.mp3?token=1&b=2") == "mp3"
assert d.get_extension("https://media.otobanana.com/x/a") == "mp3"
print("get_extension: OK")

# 3. 单个 cast 下载(写临时目录)
with tempfile.TemporaryDirectory() as tmp:
    cast_path = "a26c59d2-65f0-4fed-a8b1-56046749adf0"  # 之前验证过的真实 cast
    data = d.get_json(f"https://api.v2.otobanana.com/api/casts/{cast_path}")
    print("单条 cast 作者:", d.get_author_name(data.get("post", {})))
    ok, msg = d.download_cast(data, tmp)
    print("下载结果:", ok, "|", msg)
    # 确认文件落盘位置:作者目录下
    files = []
    for root, _, names in os.walk(tmp):
        for n in names:
            files.append(os.path.join(root, n))
    print("落盘文件:", files)

# 4. 批量下载(写临时目录,只跑 is_adult=true,验证分类 + 去重)
with tempfile.TemporaryDirectory() as tmp:
    uid = "a0de4184-75ef-40a8-b912-7d8f78d76188"
    seen = set()
    for adult in ("false", "true"):
        url = f"https://api.v2.otobanana.com/api/users/{uid}/casts?is_adult={adult}"
        while url:
            data = d.get_json(url)
            for cast in data.get("data", []):
                cid = cast.get("post_ptr_id")
                if cid in seen:
                    continue
                seen.add(cid)
                ok, msg = d.download_cast(cast, tmp)
                print(msg)
            url = data.get("next_page_url")
    print("去重后总数:", len(seen))
    # 确认所有文件都在同一作者目录下
    dirs = sorted(os.listdir(tmp))
    print("作者目录:", dirs)
