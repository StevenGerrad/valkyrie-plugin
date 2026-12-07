"""在独立 CPU 转写环境中加载本地 SeACo 模型，按工作区时间轴生成 SRT。"""
import argparse
import hashlib
import json
import logging
import re
import subprocess
from importlib.metadata import version
from pathlib import Path

from validate_srt import read_cues
from workspace import atomic, digest, read_json, save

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




def transcribe(audio: Path, duration: float, glossary: Path, cache: Path, model: Path, threads: int) -> dict:
    """冻结模型与词表版本，以三分钟左右的大块恢复转写并单独检测语音区间。

    :param audio: 已经 ffprobe 检查的本地音轨。
    :param duration: 实际音轨秒数。
    :param glossary: 当前博主的单列 UTF-8 术语表，允许缺失。
    :param cache: 当前批次任务的断点目录。
    :param model: 本地 SeACo 模型目录。
    :param threads: CPU 推理线程数。
    :returns: 已校验的 SRT 路径与转写来源信息。
    """
    import numpy as np
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    if not (model / "model.pt").is_file():
        raise ValueError(f"缺少本地 SeACo 权重，请核对 asr.model 设置：{model}")
    assets = {name: digest(model / name) for name in (
        "model.pt", "config.yaml", "configuration.json", "seg_dict", "tokens.json", "am.mvn",
    )}
    terms = glossary.read_text(encoding="utf-8-sig").splitlines() if glossary.exists() else []
    terms = list(dict.fromkeys(term.strip() for term in terms if term.strip()))
    payload = "".join(term + "\n" for term in terms).encode("utf-8")
    metadata = dict(origin="seaco", model=model.name, model_sha256=assets["model.pt"],
                    funasr_version=version("funasr"), glossary_count=len(terms),
                    glossary_sha256=hashlib.sha256(payload).hexdigest())
    vad_params = dict(min_silence_duration_ms=450, max_speech_duration_s=8, speech_pad_ms=150)
    params = [digest(audio), assets, metadata, vad_params, version("faster-whisper"),
              version("torch"), "pcm16k-silence180-v1", threads]
    cache = cache / hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()
    cache.mkdir(parents=True, exist_ok=True)
    options = {}
    if terms:
        snapshot = cache / "glossary.txt"
        atomic(snapshot, payload)
        options["hotword"] = str(snapshot.resolve())
    cuts = cache / "boundaries.json"
    if not cuts.exists():
        save(cuts, {"points": boundaries(audio, duration)})
    points = read_json(cuts)["points"]
    recognizer = None
    cues = []
    for i, (start, end) in enumerate(zip(points, points[1:])):
        chunk = cache / f"chunk-{i}.json"
        if not chunk.exists():
            if recognizer is None:
                from funasr import AutoModel

                recognizer = AutoModel(model=str(model.resolve()), device="cpu", ncpu=threads,
                                       disable_update=True, disable_pbar=True)
                logging.getLogger().setLevel(logging.WARNING)
            pcm = subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", "-ss", str(start),
                                           "-i", str(audio), "-t", str(end-start), "-ac", "1",
                                           "-ar", "16000", "-f", "s16le", "-"])
            samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
            parts = []
            for cut in get_speech_timestamps(samples, VadOptions(**vad_params)):
                a, b = cut["start"], cut["end"]
                text = recognizer.generate(input=samples[a:b], **options)[0]["text"].strip()
                text = re.sub(r"(?<=[\u3400-\u9fff]) +(?=[\u3400-\u9fff])", "", text)
                begin, finish = start + a / 16000, min(end, start + b / 16000)
                if text and round(begin * 1000) < round(finish * 1000):
                    parts.append([begin, finish, text])
            save(chunk, {"cues": parts})
        cues.extend(read_json(chunk)["cues"])
    srt = cache / "raw.srt"
    body = "\n\n".join(f"{i}\n{stamp(a)} --> {stamp(b)}\n{text}" for i, (a,b,text) in enumerate(cues, 1))
    atomic(srt, (body + "\n").encode())
    read_cues(srt, duration)
    return {"srt": str(srt), **metadata}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audio", type=Path)
    parser.add_argument("duration", type=float)
    parser.add_argument("glossary", type=Path)
    parser.add_argument("cache", type=Path)
    parser.add_argument("model", type=Path)
    parser.add_argument("threads", type=int)
    args = parser.parse_args()
    print(json.dumps(transcribe(**vars(args))))
