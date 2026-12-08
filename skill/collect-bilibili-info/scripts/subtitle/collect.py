"""采集清单中的一个分 P。audio 和 raw 分别供下载队列和转写队列调用。"""
import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path[:0] = [
    str(Path(__file__).resolve().parents[3] / "vibe-coding-execution/scripts"),
    str(Path(__file__).resolve().parents[1]),
]
from common.asr_config import add_asr_arguments
from common.srt import read_cues
from common.workspace import atomic, digest, find, now, read_json, save, write_lock

from batch import folder, history, record, task_data


def audio_duration(path: Path, expected: float) -> float:
    """核对音轨可探测且时长与所选分 P 相符。"""
    seconds = float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                             "-of", "default=nw=1:nk=1", str(path)], text=True))
    if not (seconds > 0 and abs(seconds - expected) < 3):
        raise ValueError("音轨时长与分 P 不符")
    return seconds


def download(item: dict, path: Path) -> None:
    """使用所选 BV+CID 下载公开音轨。平台错误返回给调度方。"""
    if path.is_file():
        audio_duration(path, item["duration_seconds"])
        return
    from integration.fetcher.bilibili import BilibiliFetcher

    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(".tmp")
    temporary.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=temporary) as stage:
        candidate = Path(stage) / path.name
        fetcher = BilibiliFetcher(session_dir=Path(".sessions"))
        asyncio.run(fetcher.download_audio(item["bvid"], candidate, cid=int(item["cid"]), prefer_low_bandwidth=True))
        audio_duration(candidate, item["duration_seconds"])
        os.replace(candidate, path)


def transcribe(audio: Path, item: dict, cache: Path, model_name: str, cpu_threads: int) -> tuple[Path, dict]:
    """调用采集 skill 的 CPU 环境，返回加工前原稿及其来源。"""
    runtime = Path(__file__).resolve().parents[2] / "asr" / ".venv"
    python = runtime / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.is_file():
        raise ValueError("请先运行 uv sync --locked --project skill/collect-bilibili-info/asr")
    glossary = Path("prompt") / Path(item["directory"]).parts[1] / "transcription/glossary.txt"
    duration = audio_duration(audio, item["duration_seconds"])
    run = subprocess.run([str(python), str(Path(__file__).with_name("seaco.py")), str(audio),
                          str(duration), str(glossary), str(cache), str(Path(model_name).expanduser()),
                          str(cpu_threads)], stdout=subprocess.PIPE, encoding="utf-8",
                         env={**os.environ, "PYTHONIOENCODING": "utf-8"}, check=True)
    detail = json.loads(run.stdout.strip().splitlines()[-1])
    return Path(detail.pop("srt")), detail

def publish_raw(item: dict, source: Path, backup: Path | None = None, replace_sha: str | None = None) -> dict:
    """持锁提交原稿，或按明确指定的版本修复原稿时间码。

    :param item: 冻结的分 P。
    :param source: 已备妥的 SRT。
    :param backup: 修复前保存原稿的批次路径。
    :param replace_sha: 明确获准修复的原稿 SHA-256。
    :returns: 资料 ID、原稿摘要和段数。
    :raises ValueError: 来源、原稿版本或修复范围不符。
    """
    read_cues(source, item["duration_seconds"])
    index_path = Path("data/material.json")
    raw = Path(item["directory"]) / "raw.srt"
    rel = raw.relative_to("data").as_posix()
    with write_lock():
        index = read_json(index_path)
        key, rec = find(index, item)
        sha = digest(source)
        if rec.get("raw_file") not in (None, rel):
            raise ValueError("已登记原稿位置与清单不符")
        if rec.get("content_hash") not in (None, sha, replace_sha):
            raise ValueError("原稿摘要与正式索引不符，需核对版本")
        current = digest(raw) if raw.is_file() else None
        if replace_sha:
            if not key or rec.get("raw_file") != rel or rec.get("processed_file") or current not in (replace_sha, sha):
                raise ValueError("时间码修复仅适用于版本已确认且没有加工稿的正式原稿")
            if backup is None:
                raise ValueError("时间码修复须保留原稿备份")
            if current == replace_sha and not backup.is_file():
                atomic(backup, raw.read_bytes())
            if not backup.is_file() or digest(backup) != replace_sha:
                raise ValueError("原稿备份摘要与指定旧版本不符")
            # 以同序号的原文对照限定修复范围，续跑时仍用备份确认正文。
            original = re.split(r"\n\s*\n", backup.read_text(encoding="utf-8-sig").strip())
            revised = re.split(r"\n\s*\n", source.read_text(encoding="utf-8-sig").strip())
            if [p.splitlines()[2:] for p in original] != [p.splitlines()[2:] for p in revised]:
                raise ValueError("仅允许修复时间码，原稿正文或段数发生变化")
        elif current not in (None, sha):
            raise ValueError("原稿已变化，需人工判定来源")
        if current != sha:
            atomic(raw, source.read_bytes())
        if key is None:
            key = str(index["next_id"])
            if key in index["records"]:
                raise ValueError("资料 ID 已占用")
            index["next_id"] += 1
            rec = dict(author_id=item["avatar_id"], platform="bilibili", source_key=item["bvid"],
                       source_url=item["url"], created_at=now(), published_at=item["published_at"],
                       title=item["title"], cid=item["cid"], page=item["page"], part_title=item["part_title"],
                       duration_seconds=item["duration_seconds"], processed_file=None)
            index["records"][key] = rec
        if rec.get("raw_file") != rel or rec.get("content_hash") != sha:
            rec.update(raw_file=rel, content_hash=sha, updated_at=now())
            save(index_path, index)
        stored = read_json(index_path)["records"][key]
        result = Path("data") / stored["raw_file"]
        if digest(result) != sha:
            raise ValueError("原稿读回不一致")
        detail = dict(material_id=int(key), raw_sha256=sha, raw_segments=len(read_cues(result, item["duration_seconds"])))
        if replace_sha:
            detail["previous_raw_sha256"] = replace_sha
        return detail


def main() -> None:
    """领取一个阶段，留下可增量读取的结果事件。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch")
    parser.add_argument("task")
    parser.add_argument("stage", choices=["audio", "raw"])
    parser.add_argument("--srt", type=Path, help="平台或用户提供的该分 P 字幕")
    parser.add_argument("--replace-raw-sha", help="配合 --srt 修复已有原稿时间码时指定旧版 SHA-256")
    add_asr_arguments(parser)
    args = parser.parse_args()
    if args.replace_raw_sha and (args.stage != "raw" or not args.srt or
                                 not re.fullmatch(r"[0-9a-f]{64}", args.replace_raw_sha)):
        parser.error("--replace-raw-sha 需要 raw、--srt 和有效的旧版 SHA-256")
    item = task_data(args.batch, args.task)
    events = history(args.batch, task=args.task)
    previous = events[-1]["seq"] if events else 0
    state = events[-1]["kind"] if events else "planned"
    permitted = {"planned", "retry", "audio_ready"} if args.stage == "raw" else {"planned", "retry"}
    if state not in permitted:
        raise ValueError(f"当前阶段 {state}，请从该阶段继续")
    ticket = record(args.batch, args.task, previous, args.stage + "_started", {})
    directory = Path(item["directory"])
    audio = directory / "audio.m4a"
    try:
        if args.stage == "audio":
            reused = audio.is_file()
            download(item, audio)
            kind, detail = "audio_ready", dict(bytes=audio.stat().st_size, reused=reused)
        else:
            raw = directory / "raw.srt"
            metadata = {}
            if args.srt:
                source, origin = args.srt, "repaired_srt" if args.replace_raw_sha else "provided_srt"
            elif raw.exists() and item["initial_raw"]:
                source, origin = raw, "reused_srt"
            elif args.whisper_model:
                from integration.converter import SubtitleSegment, WhisperConfig, WhisperTranscriber, render_srt

                model = args.whisper_model.expanduser().resolve(strict=True)
                duration = audio_duration(audio, item["duration_seconds"])
                config = WhisperConfig(str(model), "cpu", "int8")
                segments = WhisperTranscriber(config, cpu_threads=args.cpu_threads).transcribe(
                    audio, language="zh", simplify_chinese=True)
                source = folder(args.batch) / args.task / "whisper.srt"
                # Whisper 最后一段可能延伸到模型填充的静音区，按实测音轨时长截断。
                bounded = [SubtitleSegment(seg.start, min(seg.end, duration), seg.text)
                           for seg in segments if round(seg.start * 1000) < round(min(seg.end, duration) * 1000)]
                atomic(source, render_srt(bounded).encode("utf-8"))
                origin = "whisper"
                metadata = dict(model=model.name, model_sha256=digest(model / "model.bin"),
                                cpu_threads=args.cpu_threads, glossary_count=0,
                                segments_past_audio_end=sum(seg.end > duration for seg in segments))
            else:
                source, metadata = transcribe(audio, item, folder(args.batch) / args.task / "chunks", args.model, args.cpu_threads)
                origin = metadata["origin"]
            backup = folder(args.batch) / args.task / f"raw.before-{args.replace_raw_sha}.srt" if args.replace_raw_sha else None
            kind, detail = "raw_ready", publish_raw(item, source, backup, args.replace_raw_sha)
            detail.update(metadata)
            detail["origin"] = origin
    except Exception as exc:
        # 网络异常可能含 CDN 签名 URL；日志只收录异常类型和状态码。
        reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        record(args.batch, args.task, ticket, "failed", dict(stage=args.stage, reason=reason,
                                                            code=getattr(exc, "code", None)))
        raise
    print(json.dumps(dict(seq=record(args.batch, args.task, ticket, kind, detail), **detail)))


if __name__ == "__main__":
    main()
