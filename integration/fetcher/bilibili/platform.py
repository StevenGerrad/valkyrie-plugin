"""采集所需的 B 站详情、栏目和字幕接口。"""
import json
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen

from .auth import load_session_credential


def request_json(url: str, referer: str) -> dict:
    """仅向 B 站 API 发送登录 Cookie，重定向和字幕 CDN 请求不携带凭据。"""
    origin = urlsplit(url)
    if origin.scheme != "https":
        raise ValueError("平台资源须使用 HTTPS")
    request = Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": referer})
    if origin.netloc == "api.bilibili.com":
        credential = load_session_credential(Path(".sessions"))
        if credential:
            cookies = credential._to_sdk().get_cookies()
            request.add_unredirected_header("Cookie", "; ".join(
                f"{k}={v}" for k, v in cookies.items() if v and k != "ac_time_value"))
    with urlopen(request, timeout=30) as response:
        return json.load(response)


def fetch(endpoint: str, **params) -> dict:
    """读取平台业务数据，保留失败状态码。"""
    url = "https://api.bilibili.com" + endpoint + "?" + urlencode(params)
    result = request_json(url, "https://space.bilibili.com/")
    if result["code"] != 0:
        raise ValueError(f"{endpoint} 返回 {result['code']}")
    return result["data"]


def details(bvid: str, mid: int) -> dict:
    """只读取指定 BV 信息，并校验投稿者或联合投稿者。"""
    info = fetch("/x/web-interface/view", bvid=bvid)
    owners = [info["owner"], *(info.get("staff") or [])]
    if info["bvid"] != bvid or mid not in {int(owner["mid"]) for owner in owners}:
        raise ValueError("单条详情来源不符")
    pages = [dict(page=p["page"], cid=p["cid"], part_title=p["part"], duration_seconds=p["duration"])
             for p in info["pages"]]
    if not pages or [p["page"] for p in pages] != list(range(1, len(pages)+1)) or len({p["cid"] for p in pages}) != len(pages):
        raise ValueError("分 P 信息不完整")
    return dict(pages=pages, duration_seconds=info["duration"], pages_checked_at=datetime.now(timezone.utc).isoformat(timespec="milliseconds"))


def season(row: dict, mid: int) -> dict:
    """按合集小节读取成员，并核对平台总数。"""
    meta = row["meta"]
    for preview in row["archives"]:
        obj = fetch("/x/web-interface/view", bvid=preview["bvid"]).get("ugc_season") or {}
        if obj.get("id") != meta["season_id"] or int(obj["mid"]) != mid:
            continue
        sections = [dict(id=s["id"], title=s["title"], videos=[e["bvid"] for e in s["episodes"]])
                    for s in obj["sections"]]
        if sum(len(s["videos"]) for s in sections) != meta["total"]:
            raise ValueError(f"合集 {obj['id']} 小节成员数不符")
        return dict(type="season", id=obj["id"], title=obj["title"], sections=sections)
    raise ValueError(f"未取得合集 {meta['season_id']} 的小节结构")


def series(row: dict, mid: int) -> dict:
    """按页读取平铺系列，检查成员数及 BV 唯一性。"""
    meta = row["meta"]
    videos = []
    page = 1
    while len(videos) < meta["total"]:
        data = fetch("/x/series/archives", mid=mid, series_id=meta["series_id"], pn=page, ps=100, sort="desc")
        rows = data["archives"]
        if not rows or data["page"]["num"] != page or data["page"]["total"] != meta["total"]:
            raise ValueError("系列分页中断或总数变化")
        videos.extend(v["bvid"] for v in rows)
        page += 1
    if len(videos) != meta["total"] or len(set(videos)) != len(videos):
        raise ValueError("系列成员重复或数量不符")
    return dict(type="series", id=meta["series_id"], title=meta["name"], videos=videos)


def chinese_captions(bvid: str, cid: int, referer: str) -> tuple[list[dict] | None, int | None]:
    """读取指定分 P 的中文字幕行，区分无字幕和平台错误码。"""
    endpoint = f"https://api.bilibili.com/x/player/v2?bvid={bvid}&cid={cid}"
    reply = request_json(endpoint, referer)
    if reply["code"] != 0:
        return None, reply["code"]
    subtitle_info = reply["data"].get("subtitle") or {}
    tracks = subtitle_info.get("subtitles", [])
    track = next((row for row in tracks if "zh" in row["lan"] and row.get("subtitle_url")), None)
    if track is None:
        if reply["data"].get("need_login_subtitle") or subtitle_info.get("need_login_subtitle"):
            return None, -101
        return None, None
    subtitle = request_json(urljoin(endpoint, track["subtitle_url"]), referer)
    return [row for row in subtitle["body"] if str(row["content"]).strip()], None
