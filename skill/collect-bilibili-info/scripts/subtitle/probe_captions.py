"""按冻结清单查询公开中文字幕，给采集队列准备经过校验的 SRT。"""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.parse import urljoin
from urllib.request import Request, urlopen

import sys

sys.path[:0] = [
    str(Path(__file__).resolve().parents[3] / "vibe-coding-execution/scripts"),
    str(Path(__file__).resolve().parents[1]),
]
from batch import folder, history, manifest, record
from common.srt import read_cues, stamp


def get_json(url: str, referer: str) -> dict | list:
    """读取公开接口的 JSON。

    :param url: 平台详情或字幕地址。
    :param referer: 清单中该分 P 的来源地址。
    :returns: 平台返回的数据。
    """
    request = Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": referer})
    with urlopen(request, timeout=20) as response:
        return json.load(response)


def probe(item: dict, target: Path) -> tuple[str, int | None]:
    """探测一条分 P，写入可用字幕并区分未提供和查询失败。

    :param item: 含 BV、CID 和时长的冻结任务。
    :param target: 采集队列将读取的字幕路径。
    :returns: 状态与平台错误码，成功或未提供时错误码为空。
    """
    if target.is_file():
        read_cues(target, item["duration_seconds"])
        return "available", None
    endpoint = f"https://api.bilibili.com/x/player/v2?bvid={item['bvid']}&cid={item['cid']}"
    reply = get_json(endpoint, item["url"])
    if reply["code"] != 0:
        return "failed", reply["code"]
    tracks = reply["data"].get("subtitle", {}).get("subtitles", [])
    track = next((row for row in tracks if "zh" in row["lan"] and row.get("subtitle_url")), None)
    if track is None:
        return "unavailable", None
    subtitle = get_json(urljoin(endpoint, track["subtitle_url"]), item["url"])
    cues = [row for row in subtitle["body"] if str(row["content"]).strip()]
    with TemporaryDirectory(dir=target.parent) as temp:
        candidate = Path(temp) / target.name
        parts = [f"{index}\n{stamp(row['from'])} --> {stamp(row['to'])}\n{str(row['content']).strip()}"
                 for index, row in enumerate(cues, 1)]
        candidate.write_text("\n\n".join(parts) + "\n", encoding="utf-8")
        read_cues(candidate, item["duration_seconds"])
        candidate.replace(target)
    return "available", None


def main() -> None:
    """按批次逐条探测字幕，仅记录结果和脱敏失败信息。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch")
    parser.add_argument("--for-processing", action="store_true", help="联动补缺时保留已有加工稿")
    args = parser.parse_args()
    batches = history(args.batch, task="@batch")
    previous = batches[-1]["seq"]
    probed = {e["detail"]["task"]: e["detail"]["status"] for e in batches if e["kind"] == "caption_probe"}
    latest = {e["task"]: e["kind"] for e in history(args.batch)}
    destination = folder(args.batch) / "captions"
    destination.mkdir(exist_ok=True)
    failures = 0
    for item in manifest(args.batch)["tasks"]:
        key = item["id"]
        if (item["initial_raw"] or (args.for_processing and item["initial_processed"])
                or latest.get(key, "planned") not in {"planned", "retry"}):
            continue
        if probed.get(key) == "unavailable" or (Path(item["directory"]) / "audio.m4a").is_file():
            continue
        target = destination / (key + ".srt")
        detail = {"task": key}
        try:
            status, code = probe(item, target)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            status, code = "failed", exc.code if isinstance(exc, HTTPError) else None
            detail["error_type"] = type(exc).__name__
        detail.update(status=status, code=code)
        previous = record(args.batch, "@batch", previous, "caption_probe", detail)
        print(json.dumps(detail), flush=True)
        failures += status == "failed"
        if code in {401, 403, 412, 429, -101, -352, -412, -799}:
            raise SystemExit(f"字幕查询受限（{code}），暂停网络队列")
    if failures:
        raise SystemExit(f"字幕查询有 {failures} 项失败，按结果决定是否回退到音轨采集")


if __name__ == "__main__":
    main()
