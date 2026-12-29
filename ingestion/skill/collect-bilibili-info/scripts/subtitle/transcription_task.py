"""冻结采集任务的转写版本，恢复已完成的分块并校验原稿。"""
import hashlib
import json
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from integration.converter.seaco import SeacoTranscriber, boundaries
from ingestion.bilibili.subtitle import read_part_cues
from integration.converter.subtitle import stamp
from core.file import atomic, digest, read_json, save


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

    if not (model / "model.pt").is_file():
        raise ValueError(f"缺少本地 SeACo 权重，请核对 asr.model 设置：{model}")
    try:
        funasr_version = version("funasr")
    except PackageNotFoundError:
        raise RuntimeError("请在 Valkyrie 根目录执行 uv sync --locked --extra bilibili --extra seaco --python 3.12") from None
    assets = {name: digest(model / name) for name in (
        "model.pt", "config.yaml", "configuration.json", "seg_dict", "tokens.json", "am.mvn",
    )}
    terms = glossary.read_text(encoding="utf-8-sig").splitlines() if glossary.exists() else []
    terms = list(dict.fromkeys(term.strip() for term in terms if term.strip()))
    payload = "".join(term + "\n" for term in terms).encode("utf-8")
    metadata = dict(origin="seaco", model=model.name, model_sha256=assets["model.pt"],
                    funasr_version=funasr_version, glossary_count=len(terms),
                    glossary_sha256=hashlib.sha256(payload).hexdigest())
    vad_params = SeacoTranscriber.vad_parameters()
    params = [digest(audio), assets, metadata, vad_params, version("faster-whisper"),
              version("torch"), "pcm16k-silence180-v1", threads]
    cache = cache / hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()
    cache.mkdir(parents=True, exist_ok=True)
    snapshot = None
    if terms:
        snapshot = cache / "glossary.txt"
        atomic(snapshot, payload)
    cuts = cache / "boundaries.json"
    if not cuts.exists():
        save(cuts, {"points": boundaries(audio, duration)})
    points = read_json(cuts)["points"]
    transcriber = SeacoTranscriber(model, threads, snapshot)
    cues = []
    for i, (start, end) in enumerate(zip(points, points[1:])):
        chunk = cache / f"chunk-{i}.json"
        if not chunk.exists():
            parts = transcriber.transcribe_chunk(audio, start, end)
            save(chunk, {"cues": [[part.start, part.end, part.text] for part in parts]})
        cues.extend(read_json(chunk)["cues"])
    srt = cache / "raw.srt"
    body = "\n\n".join(f"{i}\n{stamp(a)} --> {stamp(b)}\n{text}" for i, (a,b,text) in enumerate(cues, 1))
    atomic(srt, (body + "\n").encode())
    read_part_cues(srt, duration)
    return {"srt": str(srt), **metadata}
