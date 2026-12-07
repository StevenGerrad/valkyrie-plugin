"""检查单个分 P 的 SRT 编号、正文、时间边界及可选平台时长。"""
import argparse
import re
from pathlib import Path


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


def read_cues(path: Path, duration: float | None = None) -> list[tuple[int, int]]:
    """读取有正文的连续编号字幕，返回每段的毫秒边界。"""
    cues = []
    for index, block in enumerate(re.split(r"\n\s*\n", path.read_text(encoding="utf-8-sig").strip()), 1):
        lines = block.splitlines()
        if len(lines) < 3 or lines[0].strip() != str(index) or not "".join(lines[2:]).strip():
            raise ValueError(f"字幕段 {index} 编号或正文异常")
        start, end = map(timestamp, re.split(r"\s*-->\s*", lines[1].strip()))
        if start >= end or (cues and start < cues[-1][0]):
            raise ValueError(f"字幕段 {index} 时间顺序异常")
        if duration is not None and end > (duration + 1) * 1000:
            raise ValueError(f"字幕段 {index} 超过分 P 时长")
        cues.append((start, end))
    return cues


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("srt", type=Path)
    parser.add_argument("--duration", type=float)
    args = parser.parse_args()
    print(len(read_cues(args.srt, args.duration)))
