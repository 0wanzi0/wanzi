# -*- coding: utf-8 -*-
"""
邪恶丸子观测站 - 每日数据快照脚本
================================
每天抓一次 B 站数据，存入 data/snapshots/，并生成网站用的 data/data.js

用法：
    python snapshot.py

可选（解锁视频列表/播放量）：
    把你浏览器登录B站后的 SESSDATA cookie 值存到本目录 cookie.txt
    （浏览器 F12 -> 应用/存储 -> Cookie -> SESSDATA，只填值本身）
    未提供时只抓粉丝数（无需登录的公开接口）

Windows 每日自动运行（任务计划，每天 10:00）：
    schtasks /Create /SC DAILY /ST 10:00 /TN "WanziSnapshot" ^
      /TR "python C:\\Users\\Administrator\\WorkBuddy\\2026-08-26-15-11-01\\site\\scripts\\snapshot.py"
"""
import json, time, hashlib, re, sys, urllib.request, urllib.parse
from pathlib import Path

MID = 544478660
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
ROOT = Path(__file__).resolve().parent.parent
SNAP_DIR = ROOT / "data" / "snapshots"
SNAP_DIR.mkdir(parents=True, exist_ok=True)

# WBI 签名用的固定乱序表
MIXIN_TAB = [46,47,18,2,53,8,23,32,15,50,10,31,58,3,45,35,27,43,5,49,
             33,9,42,19,29,28,14,39,12,38,41,13,37,48,7,16,24,55,40,
             61,26,17,0,1,60,51,30,4,22,25,54,21,56,59,6,63,57,62,11,
             36,20,34,44,52]


def http_get(url, cookie=None, retry=3):
    headers = {"User-Agent": UA, "Referer": f"https://space.bilibili.com/{MID}/upload/video"}
    if cookie:
        headers["Cookie"] = cookie
    for i in range(retry):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:
            if i == retry - 1:
                print(f"[warn] GET 失败 {url[:60]}... : {e}")
                return None
            time.sleep(3)


def load_cookie():
    """读取可选的 SESSDATA cookie"""
    p = Path(__file__).parent / "cookie.txt"
    if p.exists():
        val = p.read_text(encoding="utf-8").strip()
        if val:
            return f"SESSDATA={val}"
    return None


def get_fingerprint_cookie():
    """拿匿名的 buvid 指纹 cookie（降低风控概率）"""
    spi = http_get("https://api.bilibili.com/x/frontend/finger/spi")
    if spi and spi.get("code") == 0:
        b3 = spi["data"]["b_3"]
        return f"buvid3={b3}"
    return "buvid3=x"


def wbi_mixin_key():
    """从 nav 接口取 WBI 签名密钥"""
    nav = http_get("https://api.bilibili.com/x/web-interface/nav")
    if not nav:
        return None
    try:
        img = re.search(r"/([0-9a-f]+)\.png", nav["data"]["wbi_img"]["img_url"]).group(1)
        sub = re.search(r"/([0-9a-f]+)\.png", nav["data"]["wbi_img"]["sub_url"]).group(1)
        raw = img + sub
        return "".join(raw[i] for i in MIXIN_TAB)[:32]
    except Exception:
        return None


def wbi_sign(params, key):
    params = dict(params)
    params["wts"] = int(time.time())
    cleaned = {k: re.sub(r"[!'()*]", "", str(v)) for k, v in params.items()}
    qs = urllib.parse.urlencode(sorted(cleaned.items()))
    params["w_rid"] = hashlib.md5((qs + key).encode()).hexdigest()
    return urllib.parse.urlencode(params)


def fetch_follower(cookie):
    """粉丝数：公开接口，无需登录"""
    data = http_get(f"https://api.bilibili.com/x/relation/stat?vmid={MID}", cookie)
    if data and data.get("code") == 0:
        return data["data"]["follower"]
    return None


def fetch_videos(sessdata):
    """视频列表：需要 SESSDATA 登录 cookie，带 WBI 签名翻页抓取"""
    if not sessdata:
        return None
    cookie = f"{sessdata}; {get_fingerprint_cookie()}"
    key = wbi_mixin_key()
    if not key:
        print("[warn] WBI key 获取失败")
        return None
    videos, page = [], 1
    while page <= 10:  # 最多 10 页 500 条
        qs = wbi_sign({"mid": MID, "ps": 50, "pn": page, "order": "pubdate",
                       "platform": "web", "web_location": "1550101", "order_avoided": "true"}, key)
        data = http_get("https://api.bilibili.com/x/space/wbi/arc/search?" + qs, cookie)
        if not data or data.get("code") != 0:
            print(f"[warn] 视频列表第{page}页失败: {data.get('message') if data else 'no resp'}")
            break
        vlist = data["data"]["list"]["vlist"]
        if not vlist:
            break
        for v in vlist:
            videos.append({
                "bvid": v["bvid"],
                "title": v["title"],
                "pic": v["pic"],
                "play": v["play"],
                "comment": v.get("comment", 0),
                "duration": v.get("length", ""),
                "created": v["created"],
                "url": f"https://www.bilibili.com/video/{v['bvid']}",
            })
        total = data["data"]["page"]["count"]
        if page * 50 >= total:
            break
        page += 1
        time.sleep(2)
    return videos


def main():
    today = time.strftime("%Y-%m-%d")
    sessdata = load_cookie()
    cookie = sessdata or get_fingerprint_cookie()

    follower = fetch_follower(cookie)
    if follower is None:
        print("[error] 粉丝数抓取失败，退出")
        sys.exit(1)

    videos = fetch_videos(sessdata)

    snap = {
        "date": today,
        "follower": follower,
        "video_count": len(videos) if videos is not None else None,
        "total_play": sum(v["play"] for v in videos) if videos is not None else None,
    }
    snap_path = SNAP_DIR / f"{today}.json"
    snap_path.write_text(json.dumps(snap, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[ok] 快照已写入 {snap_path.name}: 粉丝 {follower}")

    # ---- 聚合所有快照，生成 data.js ----
    snaps = []
    for f in sorted(SNAP_DIR.glob("*.json")):
        try:
            snaps.append(json.loads(f.read_text(encoding="utf-8")))
        except Exception:
            pass

    # 视频数据：优先用本次抓的；否则沿用上一次缓存的 videos.json
    cache_path = ROOT / "data" / "videos.json"
    if videos is not None:
        cache_path.write_text(json.dumps(videos, ensure_ascii=False, indent=2), encoding="utf-8")
    elif cache_path.exists():
        videos = json.loads(cache_path.read_text(encoding="utf-8"))

    site_data = {
        "updated": time.strftime("%Y-%m-%d %H:%M"),
        "mid": MID,
        "spaceUrl": f"https://space.bilibili.com/{MID}",
        "snapshots": snaps,
        "videos": videos or [],
        "videosLocked": videos is None,  # True = 尚未配置 SESSDATA
    }
    js = "window.SITE_DATA = " + json.dumps(site_data, ensure_ascii=False) + ";\n"
    (ROOT / "data" / "data.js").write_text(js, encoding="utf-8")
    print(f"[ok] data.js 已生成（{len(snaps)} 个快照，{len(videos or [])} 个视频）")


if __name__ == "__main__":
    main()
