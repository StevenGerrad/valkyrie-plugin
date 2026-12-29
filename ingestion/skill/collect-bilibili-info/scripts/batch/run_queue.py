"""单个主调度进程的采集流水线，每个子进程只负责一个分 P 的一个阶段。"""
import argparse
import json
import subprocess
import sys
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common.asr_config import add_asr_arguments
from core.execution.batch import history, manifest
from ingestion.storage.impl.local_file.workspace import subtitle_task_paths, workspace_path


def run_stage(batch: str, item: dict, stage: str, model: str, srt: Path | None,
              cpu_threads: int | None = None, whisper_model: Path | None = None) -> tuple[bool, str]:
    """通过项目解释器启动独立工作进程，返回简短结果。"""
    cmd = [sys.executable, "-B", str(Path(__file__).resolve().parents[1] / "subtitle" / "collect.py"), batch, item["id"], stage, "--model", model]
    if whisper_model is not None:
        cmd += ["--whisper-model", str(whisper_model)]
    if cpu_threads is not None:
        cmd += ["--cpu-threads", str(cpu_threads)]
    if srt is not None and stage == "raw":
        cmd += ["--srt", str(srt)]
    child = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    lines = (child.stderr if child.returncode else child.stdout).strip().splitlines()
    return child.returncode == 0, lines[-1][:240] if lines else str(child.returncode)


def main() -> None:
    """按机器容量分别限制下载、转写并发，并在有短稿时保留一路短任务。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch")
    parser.add_argument("--downloads", type=int, default=4, choices=range(1,5))
    add_asr_arguments(parser, queue=True)
    parser.add_argument("--captions", type=Path, help="已取得的平台或用户字幕目录，文件名为 <任务ID>.srt")
    parser.add_argument("--for-processing", action="store_true", help="联动补缺时保留已有加工稿")
    args = parser.parse_args()
    latest = {e["task"]: e for e in history(args.batch)}
    items = manifest(args.batch)["tasks"]
    audio, ready, captions = [], [], {}
    for item in items:
        key = item["id"]
        if args.for_processing and item["initial_processed"]:
            continue
        event = latest.get(key, {})
        state = event.get("kind", "planned")
        if state not in ("planned", "retry", "audio_ready"):
            continue
        if state == "retry" and event["detail"].get("stage") == "proof":
            continue
        srt = args.captions/key if args.captions else None
        srt = srt.with_suffix(".srt") if srt else None
        captions[key] = srt if srt and srt.is_file() else None
        _, directory = subtitle_task_paths(item)
        if item["initial_raw"] or captions[key] or state == "audio_ready" or workspace_path(directory, "audio.m4a").is_file():
            ready.append(item)
        else:
            audio.append(item)
    audio.sort(key=lambda t: t["duration_seconds"])
    futures = {}
    failures = 0
    stop_network = False
    with ThreadPoolExecutor(args.asr + args.downloads) as pool:
        while audio or ready or futures:
            active_audio = sum(stage == "audio" for stage, _, _ in futures.values())
            while audio and active_audio < args.downloads and not stop_network:
                item = audio.pop(0)
                f = pool.submit(run_stage, args.batch, item, "audio", args.model, None)
                futures[f] = ("audio", item, False)
                active_audio += 1
            active_raw = len(futures) - active_audio
            while ready and active_raw < args.asr:
                short = not any(is_short for _, _, is_short in futures.values())
                item = (min if short else max)(ready, key=lambda t: t["duration_seconds"])
                ready.remove(item)
                f = pool.submit(run_stage, args.batch, item, "raw", args.model, captions[item["id"]], args.cpu_threads, args.whisper_model)
                futures[f] = ("raw", item, short)
                active_raw += 1
            if not futures:
                break
            finished, _ = wait(futures, return_when=FIRST_COMPLETED)
            for future in finished:
                stage, item, _ = futures.pop(future)
                ok, message = future.result()
                if ok and stage == "audio":
                    ready.append(item)
                if not ok:
                    failures += 1
                    if stage == "audio" and any(code in message for code in ("403", "412", "429", "-352", "-799", "BilibiliSessionError")):
                        stop_network = True
                print(json.dumps(dict(task=item["id"], stage=stage, ok=ok, result=message), ensure_ascii=False), flush=True)
    if failures or audio:
        raise SystemExit(f"失败 {failures} 项，未发起下载 {len(audio)} 项；按事件恢复")


if __name__ == "__main__":
    main()

