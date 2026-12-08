"""SeACo CPU 模型推理和静音分块。"""
import re
import subprocess
from pathlib import Path

from .subtitle import SubtitleSegment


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


class SeacoTranscriber:
    """在 CPU 上复用本地模型，将已知时间区间内的音频转换成绝对时间字幕。"""

    def __init__(self, model: Path, threads: int, glossary: Path | None = None) -> None:
        """指定本地模型、CPU 线程数和可选的单列 UTF-8 术语表。"""
        if threads < 1:
            raise ValueError("CPU 线程数必须为正整数")
        if not (model / "model.pt").is_file():
            raise FileNotFoundError(f"缺少 SeACo 模型权重：{model}")
        self.model = model.resolve()
        self.threads = threads
        self.glossary = glossary.resolve() if glossary is not None else None
        self._recognizer = None

    @staticmethod
    def vad_parameters() -> dict:
        """返回本后端实际采用的语音检测参数，供调用方记录版本。"""
        return dict(min_silence_duration_ms=450, max_speech_duration_s=8, speech_pad_ms=150)

    def transcribe(self, audio: Path, duration: float) -> list[SubtitleSegment]:
        """按静音边界识别整段音轨；调用方提供音频秒数。"""
        if duration <= 0:
            raise ValueError("音频时长必须为正数")
        points = boundaries(audio, duration)
        segments = []
        for start, end in zip(points, points[1:]):
            segments.extend(self.transcribe_chunk(audio, start, end))
        return segments

    def transcribe_chunk(self, audio: Path, start: float, end: float) -> list[SubtitleSegment]:
        """识别音轨 [start, end) 区间，返回以整条音轨起点为基准的字幕片段。"""
        import numpy as np
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        from funasr import AutoModel

        if not 0 <= start < end:
            raise ValueError("无效的音频区间")
        if self._recognizer is None:
            self._recognizer = AutoModel(model=str(self.model), device="cpu", ncpu=self.threads,
                                         disable_update=True, disable_pbar=True, log_level="WARNING")
        pcm = subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", "-ss", str(start),
                                       "-i", str(audio), "-t", str(end-start), "-ac", "1",
                                       "-ar", "16000", "-f", "s16le", "-"])
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
        options = {"hotword": str(self.glossary)} if self.glossary is not None else {}
        parts = []
        for cut in get_speech_timestamps(samples, VadOptions(**self.vad_parameters())):
            a, b = cut["start"], cut["end"]
            text = self._recognizer.generate(input=samples[a:b], **options)[0]["text"].strip()
            text = re.sub(r"(?<=[㐀-鿿]) +(?=[㐀-鿿])", "", text)
            begin, finish = start + a / 16000, min(end, start + b / 16000)
            if text and round(begin * 1000) < round(finish * 1000):
                parts.append(SubtitleSegment(begin, finish, text))
        return parts
