"""采集清单中的一个分 P。audio 和 raw 分别供下载队列和转写队列调用。"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.request import Request, urlopen

from asr_config import add_asr_arguments
from validate_srt import read_cues
from workspace import atomic, digest, find, now, read_json, save, write_lock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "vibe-coding-execution/scripts"))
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
    headers = {"User-Agent": "Mozilla/5.0", "Referer": item["url"]}
    url = f"https://api.bilibili.com/x/player/playurl?bvid={item['bvid']}&cid={item['cid']}&fnval=16"
    with urlopen(Request(url, headers=headers), timeout=30) as response:
        api = json.load(response)
    if api["code"]:
        raise ValueError(f"播放接口返回 {api['code']}")
    track = min(api["data"]["dash"]["audio"], key=lambda a: a["bandwidth"])
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as out, urlopen(Request(track["baseUrl"], headers=headers), timeout=90) as response:
            shutil.copyfileobj(response, out)
        audio_duration(Path(name), item["duration_seconds"])
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def stamp(seconds: float) -> str:
    """将秒数转换为 SRT 毫秒时间码。"""
    minutes, ms = divmod(round(seconds * 1000), 60000)
    h, m = divmod(minutes, 60)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def boundaries(audio: Path, duration: float) -> list[float]:
    """靠近三分钟处分块，优先在静音间隙切开，减少切断词句。"""
    points = [0.0]
    if duration > 225:
        detected = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-i", str(audio),
                                   "-af", "silencedetect=noise=-34dB:d=0.28", "-vn", "-f", "null", "-"],
                                  capture_output=True, text=True, errors="replace", check=True)
        gaps = [float(end)-float(width)/2 for end, width in
                re.findall(r"silence_end: ([\d.]+) \| silence_duration: ([\d.]+)", detected.stderr)]
        while duration - points[-1] > 225:
            target = points[-1] + 180
            nearby = [t for t in gaps if abs(t-target) < 27]
            points.append(min(nearby, key=lambda t: abs(t-target)) if nearby else target)
    return [*points, duration]


def transcribe(audio: Path, item: dict, cache: Path, model_name: str, cpu_threads: int) -> Path:
    """按音轨摘要、模型和解码参数隔离断点缓存。"""
    import hashlib
    import importlib.metadata
    import numpy as np
    from faster_whisper import BatchedInferencePipeline, WhisperModel
    from opencc import OpenCC

    duration = audio_duration(audio, item["duration_seconds"])
    glossary = Path("prompt") / Path(item["directory"]).parts[1] / "transcription/glossary.md"
    prompt = glossary.read_text(encoding="utf-8-sig") if glossary.exists() else ""
    params = [digest(audio), model_name, prompt, "zh-int8-beam1-vad-silence180-v1",
              importlib.metadata.version("faster-whisper")]
    cache = cache / hashlib.sha256(json.dumps(params).encode()).hexdigest()
    cache.mkdir(parents=True, exist_ok=True)
    pipeline = None
    convert = OpenCC("t2s")
    cues = []
    cuts = cache / "boundaries.json"
    if not cuts.exists():
        save(cuts, {"points": boundaries(audio, duration)})
    points = read_json(cuts)["points"]
    for i, (start, end) in enumerate(zip(points, points[1:])):
        chunk = cache / f"chunk-{i}.json"
        if not chunk.exists():
            if pipeline is None:
                model = WhisperModel(model_name, device="cpu", compute_type="int8",
                                     cpu_threads=cpu_threads, local_files_only=True)
                pipeline = BatchedInferencePipeline(model)
            length = end - start
            blob = subprocess.check_output(["ffmpeg", "-v", "error", "-ss", str(start), "-i", str(audio),
                                            "-t", str(length), "-ac", "1", "-ar", "16000", "-f", "s16le", "-"])
            samples = np.frombuffer(blob, dtype=np.int16).astype(np.float32) / 32768
            segments, _ = pipeline.transcribe(samples, language="zh", beam_size=1, batch_size=8,
                                              vad_filter=True, initial_prompt=prompt or None)
            parts = [[start+s.start, start+min(s.end, length), convert.convert(s.text.strip())]
                     for s in segments if s.text.strip() and round(s.start*1000) < round(min(s.end, length)*1000)]
            save(chunk, {"cues": parts})
        cues.extend(read_json(chunk)["cues"])
    srt = cache / "raw.srt"
    body = "\n\n".join(f"{i}\n{stamp(a)} --> {stamp(b)}\n{text}" for i,(a,b,text) in enumerate(cues, 1))
    atomic(srt, (body + "\n").encode())
    read_cues(srt, item["duration_seconds"])
    return srt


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
    parser.add_argument("--model", default="small")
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
            if args.srt:
                source, origin = args.srt, "repaired_srt" if args.replace_raw_sha else "provided_srt"
            elif raw.exists() and item["initial_raw"]:
                source, origin = raw, "reused_srt"
            else:
                source = transcribe(audio, item, folder(args.batch) / args.task / "chunks", args.model, args.cpu_threads)
                origin = "whisper"
            backup = folder(args.batch) / args.task / f"raw.before-{args.replace_raw_sha}.srt" if args.replace_raw_sha else None
            kind, detail = "raw_ready", publish_raw(item, source, backup, args.replace_raw_sha)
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

