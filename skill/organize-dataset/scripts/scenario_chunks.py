"""从已对齐的加工稿生成场景候选，或按同一视频时间轴校验已有场景稿。"""

import argparse
import json
from pathlib import Path

from core.file import atomic


def assemble(sections: list, intervals: list, *, check_text: bool) -> list[dict]:
    """依次消费完整加工段，按首尾时间生成每块并核对覆盖范围。"""
    fields = {"key", "start_time", "end_time"}
    if check_text:
        fields.add("text")
    if not isinstance(intervals, list) or not intervals:
        raise ValueError("场景稿或区间清单必须为非空数组")
    chunks = []
    cursor = 0
    for number, interval in enumerate(intervals, 1):
        if not isinstance(interval, dict) or set(interval) != fields:
            raise ValueError(f"第 {number} 块字段错误，期望 {sorted(fields)}")
        key = interval["key"]
        if not isinstance(key, str) or not key.strip():
            raise ValueError(f"第 {number} 块缺少标签")
        start, end = interval["start_time"], interval["end_time"]
        if type(start) not in (int, float) or type(end) not in (int, float) or not 0 <= start < end:
            raise ValueError(f"第 {number} 块的开始或结束时间无效")
        first = cursor
        if cursor >= len(sections) or sections[cursor]["start_time"] != start:
            raise ValueError(f"第 {number} 块起点 {start} 未对齐下一加工段")
        while cursor < len(sections) and sections[cursor]["end_time"] <= end:
            cursor += 1
        if cursor == first or sections[cursor - 1]["end_time"] != end:
            raise ValueError(f"第 {number} 块终点 {end} 未对齐加工段")
        text = "".join(section["text"] for section in sections[first:cursor])
        if not text.strip() or (check_text and interval["text"] != text):
            raise ValueError(f"第 {number} 块正文为空或与加工稿不一致")
        chunks.append({"key": key, "start_time": start, "end_time": end, "text": text})
    if cursor != len(sections):
        raise ValueError("末块未覆盖到加工稿结尾")
    return chunks


def main() -> None:
    """指定输出路径时从三字段清单生成候选，省略时只读核验四字段稿。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("processed", type=Path, help="已通过一对一校验的加工稿")
    parser.add_argument("intervals", type=Path, help="区间清单或待验收场景稿")
    parser.add_argument("--output", type=Path, help="生成候选稿的路径")
    args = parser.parse_args()
    if args.output and args.output.resolve() in {args.processed.resolve(), args.intervals.resolve()}:
        parser.error("候选稿路径与输入文件重合")
    try:
        sections = json.loads(args.processed.read_bytes())["sections"]
        intervals = json.loads(args.intervals.read_bytes())
        chunks = assemble(sections, intervals, check_text=args.output is None)
        if args.output:
            atomic(args.output, (json.dumps(chunks, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    except (KeyError, OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(f"已核对 {len(chunks)} 个场景块，覆盖 {len(sections)} 个加工段")


if __name__ == "__main__":
    main()
