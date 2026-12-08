"""定义可按时间引用的字幕片段及 SRT 序列化。"""

import math
import re
from pathlib import Path
from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class SubtitleSegment:
    """表示一个字幕片段，起止位置均为相对于输入媒体起点的秒数。"""

    start: float
    end: float
    text: str

    def __post_init__(self) -> None:
        """校验时间轴和字幕文本，供调用方直接构造或接收转录结果。

        :raises ValueError: 时间非有限值、范围无效或文本为空白。
        """
        if not (math.isfinite(self.start) and math.isfinite(self.end) and 0 <= self.start <= self.end):
            raise ValueError("字幕时间必须为有限秒数，且满足 0 <= start <= end")
        if not self.text.strip():
            raise ValueError("字幕文本不能为空")


def _srt_time(seconds: float) -> str:
    """将秒数舍入到最近的毫秒，生成 SRT 时间戳。

    :param seconds: 非负的有限秒数。
    :returns: 使用逗号分隔毫秒的 SRT 时间戳。
    """
    whole_seconds = int(seconds)
    carry, milliseconds = divmod(round((seconds - whole_seconds) * 1000), 1000)
    total_seconds = whole_seconds + carry
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{milliseconds:03d}"


def render_srt(segments: Iterable[SubtitleSegment]) -> str:
    """按调用方提供的顺序将字幕片段序列化为 SRT 文本。

    :param segments: 带有起止秒数的字幕片段。空序列生成空字符串。
    :returns: 使用 LF 换行的 SRT 文本，可由调用方保存为 UTF-8 文件。
    """
    cues = []
    for index, segment in enumerate(segments, start=1):
        # SRT 用空行分隔字幕块，移除正文中的空白行以保留片段边界。
        text = "\n".join(line for line in segment.text.splitlines() if line.strip())
        cues.append(f"{index}\n{_srt_time(segment.start)} --> {_srt_time(segment.end)}\n{text}\n\n")
    return "".join(cues)


def stamp(seconds: float) -> str:
    """将秒数转换为 SRT 毫秒时间码。"""
    minutes, ms = divmod(round(seconds * 1000), 60000)
    h, m = divmod(minutes, 60)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def timestamp(value: str) -> int:
    """把 SRT 时间转换为毫秒。"""
    match = re.fullmatch(r"(\d{2,}):([0-5]\d):([0-5]\d),(\d{3})", value)
    if not match:
        raise ValueError(f"无效时间码 {value}")
    hours, minutes, seconds, ms = map(int, match.groups())
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + ms


def read_cues(path: Path, max_end_seconds: float | None = None) -> list[tuple[int, int]]:
    """读取有正文的连续编号字幕，返回每段的毫秒边界。"""
    cues = []
    for index, block in enumerate(re.split(r"\n\s*\n", path.read_text(encoding="utf-8-sig").strip()), 1):
        lines = block.splitlines()
        if len(lines) < 3 or lines[0].strip() != str(index) or not "".join(lines[2:]).strip():
            raise ValueError(f"字幕段 {index} 编号或正文异常")
        start, end = map(timestamp, re.split(r"\s*-->\s*", lines[1].strip()))
        if start >= end or (cues and start < cues[-1][0]):
            raise ValueError(f"字幕段 {index} 时间顺序异常")
        if max_end_seconds is not None and end > max_end_seconds * 1000:
            raise ValueError(f"字幕段 {index} 超过允许的结束时间")
        cues.append((start, end))
    return cues
