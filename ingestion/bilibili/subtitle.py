"""按 Bilibili 分 P 时长校验原始字幕。"""
import argparse
from pathlib import Path

from integration.converter.subtitle import read_cues


def read_part_cues(path: Path, duration: float | None = None) -> list[tuple[int, int]]:
    """平台的分 P 时长按秒记录，允许末段超出标称时长一秒。"""
    return read_cues(path, max_end_seconds=None if duration is None else duration + 1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("srt", type=Path)
    parser.add_argument("--duration", type=float)
    args = parser.parse_args()
    print(len(read_part_cues(args.srt, args.duration)))
