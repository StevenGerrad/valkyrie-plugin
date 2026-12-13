"""加工稿 LCS 自查和统计。只返回数字与字幕编号，不修改正文或批次状态。"""

from collections import Counter
from dataclasses import dataclass
from itertools import groupby

from rapidfuzz.distance import LCSseq


@dataclass(frozen=True)
class Settings:
    """区间分析参数，比例采用百分数。"""

    short_cue_chars: int = 8
    window_radius: int = 2
    max_window_radius: int = 6
    min_window_chars: int = 80
    difference_chars: int = 30
    low_similarity: float = 70
    severe_similarity: float = 50
    drift_run_length: int = 5
    examples: int = 5


def normalize(text: str) -> str:
    """只在比较副本中忽略大小写、标点和空白。"""
    return "".join(c for c in text.casefold() if c.isalnum())


def percent(n: int, d: int) -> float | None:
    """空分母表示无可比内容。"""
    return round(100 * n / d, 2) if d else None


def compare(a: str, b: str) -> dict:
    """计算有序匹配数、两侧未匹配量及各自的覆盖率。"""
    m = LCSseq.similarity(a, b)
    return dict(similarity=percent(2*m, len(a)+len(b)), retention=percent(m, len(a)),
                source_match=percent(m, len(b)), length_ratio=percent(len(b), len(a)),
                unmatched_raw=len(a)-m, unmatched_new=len(b)-m, matched=m)


def locations(a: list[str], b: list[str], start: int, end: int, center: int) -> Counter:
    """从局部 LCS 路径取新稿中心条的来源。重复片段优先归给最近的完整匹配。"""
    if not b[center]:  # 纯标点归一化后无字符可追踪，原稿缺字仍由 compare 统计。
        return Counter()
    if a[center] == b[center]:
        return Counter({0: len(b[center])})
    raw = "".join(a[start:end])
    new = "".join(b[start:end])
    owner = [j for j in range(start, end) for _ in a[j]]
    left = sum(map(len, b[start:center]))
    right = left + len(b[center])
    counts = Counter()
    for op, i, _, j, stop in LCSseq.opcodes(raw, new):
        if op != "equal" or j >= right or stop <= left:
            continue
        lo, hi = max(j, left), min(stop, right)
        fragment = new[lo:hi]
        source = owner[i+lo-j:i+hi-j]
        if source[0] == source[-1] and source[0] != center:
            distance = abs(source[0] - center)
            closer = [k for k in range(start, end)
                      if abs(k-center) < distance and fragment in a[k]]
            if closer:
                source = [min(closer, key=lambda k: abs(k-center))] * len(fragment)
        counts.update(k-center for k in source)
    return counts


def analyze(raw: list[str], sections: list[dict], *, full: bool = False,
            settings: Settings = Settings()) -> dict:
    """逐条与自适应窗口对照；全文 LCS 留给读回后的报告。"""
    a = list(map(normalize, raw))
    b = [normalize(x["text"]) for x in sections]
    cfg = settings
    warnings = []
    changed = []
    totals = Counter()
    directions = []
    max_seconds = 0
    cue_matches = window_matches = window_size = 0
    for i, (x, y) in enumerate(zip(a, b, strict=True)):
        cue = compare(x, y)
        cue_matches += cue["matched"]
        if x != y:
            changed.append(dict(cue=i+1, similarity=cue["similarity"]))
        radius = cfg.window_radius
        while True:
            start, end = max(0, i-radius), min(len(a), i+radius+1)
            before = "".join(a[start:end])
            if len(before) >= cfg.min_window_chars or radius >= cfg.max_window_radius:
                break
            radius += 1
        after = "".join(b[start:end])
        window = compare(before, after)
        window_matches += window["matched"]
        window_size += len(before) + len(after)
        offsets = locations(a, b, start, end, i)
        totals.update(offsets)
        for offset in offsets:
            seconds = abs(sections[i+offset]["start_time"] - sections[i]["start_time"])
            max_seconds = max(max_seconds, seconds)
        # 只以覆盖了新稿过半且达到最短长度的同一来源判断方向。
        delta = next((k for k, n in offsets.items() if n >= cfg.short_cue_chars and n*2 > len(y)), 0)
        directions.append((delta > 0) - (delta < 0))
        flags = []
        if max(len(x), len(y)) >= cfg.short_cue_chars:
            if cue["similarity"] < cfg.low_similarity:
                flags.append("low_cue")
            if max(cue["unmatched_raw"], cue["unmatched_new"]) > cfg.difference_chars:
                flags.append("large_difference")
            if delta:
                flags.append("shift")
        if max(len(before), len(after)) >= cfg.min_window_chars and window["similarity"] < cfg.low_similarity:
            flags.append("very_low_window" if window["similarity"] < cfg.severe_similarity else "low_window")
        if flags:
            warnings.append(dict(cue=i+1, flags=flags, offset=delta, bounds=[start+1, end],
                                 local=cue, window=window))

    runs = []
    pos = 1
    longest = 0
    for direction, group in groupby(directions):
        size = len(list(group))
        if direction:
            longest = max(longest, size)
            if size >= cfg.drift_run_length:
                runs.append(dict(first=pos, last=pos+size-1, direction=direction))
        pos += size
    total = totals.total()
    adjacent = totals[-1] + totals[1]
    warnings.sort(key=lambda w: (w["window"]["similarity"], w["local"]["similarity"] or 0))
    result = dict(cue_similarity=percent(2*cue_matches, sum(map(len, a))+sum(map(len, b))),
                  window_similarity=percent(2*window_matches, window_size),
                  same=percent(totals[0], total), adjacent=percent(adjacent, total),
                  distant=percent(total-adjacent-totals[0], total),
                  max_seconds=round(max_seconds, 3), longest_run=longest, runs=runs,
                  warning_count=len(warnings), examples=warnings if full else warnings[:cfg.examples])
    if full:
        result["lowest_cues"] = sorted(changed, key=lambda c: c["similarity"])[:3]
        result["whole"] = compare("".join(a), "".join(b))
    return result
