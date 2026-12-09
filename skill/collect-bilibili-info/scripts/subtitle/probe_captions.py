"""按冻结清单查询公开中文字幕，给采集队列准备经过校验的 SRT。"""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError



from integration.fetcher.error import FetchError
from core.execution.batch import folder, history, manifest, record
from ingestion.bilibili.subtitle import read_part_cues
from ingestion.storage.impl.local_file.workspace import subtitle_task_paths, workspace_path
from integration.converter.subtitle import stamp


def probe(item: dict, target: Path) -> tuple[str, int | None]:
    """探测一条分 P，写入可用字幕并区分未提供和查询失败。

    :param item: 含 BV、CID 和时长的冻结任务。
    :param target: 采集队列将读取的字幕路径。
    :returns: 状态与平台错误码，成功或未提供时错误码为空。
    """
    if target.is_file():
        read_part_cues(target, item["duration_seconds"])
        return "available", None
    from integration.fetcher.bilibili.platform import chinese_captions

    cues, code = chinese_captions(item["bvid"], item["cid"], item["url"])
    if code is not None:
        return "failed", code
    if cues is None:
        return "unavailable", None
    with TemporaryDirectory(dir=target.parent) as temp:
        candidate = Path(temp) / target.name
        parts = [f"{index}\n{stamp(row['from'])} --> {stamp(row['to'])}\n{str(row['content']).strip()}"
                 for index, row in enumerate(cues, 1)]
        candidate.write_text("\n\n".join(parts) + "\n", encoding="utf-8")
        read_part_cues(candidate, item["duration_seconds"])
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
        _, directory = subtitle_task_paths(item)
        if probed.get(key) == "unavailable" or workspace_path(directory, "audio.m4a").is_file():
            continue
        target = destination / (key + ".srt")
        detail = {"task": key}
        try:
            status, code = probe(item, target)
        except (FetchError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            status, code = "failed", exc.code if isinstance(exc, HTTPError) else None
            detail["error_type"] = type(exc).__name__
        detail.update(status=status, code=code)
        previous = record(args.batch, "@batch", previous, "caption_probe", detail)
        print(json.dumps(detail), flush=True)
        failures += status == "failed"
        if detail.get("error_type") == "BilibiliSessionError" or code in {401, 403, 412, 429, -101, -352, -412, -799}:
            raise SystemExit(f"字幕查询受限（{code}），暂停网络队列")
    if failures:
        raise SystemExit(f"字幕查询有 {failures} 项失败，按结果决定是否回退到音轨采集")


if __name__ == "__main__":
    main()
