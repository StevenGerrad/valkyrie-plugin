"""SeACo CPU 模型推理和静音分块。"""
import logging
import re
import subprocess
from pathlib import Path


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


def recognize_chunk(audio, start, end, model, threads, vad_params, options, recognizer=None):
    """识别一个音频块，返回绝对时间字幕以及可复用的模型实例。"""
    import numpy as np
    from faster_whisper.vad import VadOptions, get_speech_timestamps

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
    return parts, recognizer
