"""按 Bilibili 分 P 时长校验原始字幕。"""
import argparse
import math
import re
from pathlib import Path

from integration.converter.subtitle import read_cues


def read_part_cues(path: Path, duration: float | None = None) -> list[tuple[int, int]]:
    """平台的分 P 时长按秒记录，允许末段超出标称时长一秒。"""
    return read_cues(path, max_end_seconds=None if duration is None else duration + 1)


DEFAULT_ENGLISH_CHAR_WEIGHT = 4
ENGLISH_SPAN = re.compile(r"""[A-Za-z][A-Za-z \t.,:;!?'"()/’“”–—\-]*""")


def equivalent_chars(text: str, english_char_weight: float = DEFAULT_ENGLISH_CHAR_WEIGHT) -> float:
    """按英文段折算单条字幕的等效字数，保留小数。

    :param text: 字幕正文，不含序号和时间码。
    :param english_char_weight: 折算为一个字的英文字符数。
    :returns: 中文等非英文字母及数字计全重，英文段含内部空格和标点。
    """
    if not math.isfinite(english_char_weight) or english_char_weight <= 0:
        raise ValueError('英文折算除数必须为有限正数')
    full = sum(ch.isalnum() and not (ch.isascii() and ch.isalpha()) for ch in text)
    english = sum(len(m.group().rstrip(' \t')) for m in ENGLISH_SPAN.finditer(text))
    return full + english / english_char_weight


def read_part_rows(path: Path, duration: float | None = None) -> list[list]:
    """校验并读取原字幕正文和时间边界。"""
    spans = read_part_cues(path, duration)
    blocks = re.split(r'\n\s*\n', path.read_text(encoding='utf-8-sig').strip())
    return [[a, b, block.split('\n', 2)[2]] for (a, b), block in zip(spans, blocks, strict=True)]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("srt", type=Path)
    parser.add_argument("--duration", type=float)
    args = parser.parse_args()
    print(len(read_part_cues(args.srt, args.duration)))
