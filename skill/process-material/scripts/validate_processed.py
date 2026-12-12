"""核对加工稿的来源、连续原段覆盖和全文关键词。"""
import argparse
import json
from pathlib import Path

from pydantic import TypeAdapter

from ingestion.bilibili.subtitle import read_part_cues
from ingestion.entity.processed_material import SubtitleReviewIssue

_REVIEW_ISSUES = TypeAdapter(list[SubtitleReviewIssue])


def validate(
    srt: Path, processed: Path, bvid: str, cid: int, duration: float | None,
    *, one_to_one: bool = False, expected_body: Path | None = None,
) -> int:
    """逐段消费原稿时间区间，返回核验通过的加工段数。"""
    cues = read_part_cues(srt, duration)
    data = json.loads(processed.read_text(encoding="utf-8-sig"))
    if data["bvid"] != bvid or data["cid"] != cid or not isinstance(data["title"], str):
        raise ValueError("来源或标题错误")
    keywords = data["global_keywords"]
    if not isinstance(keywords, list) or not all(isinstance(word, str) and word.strip() for word in keywords):
        raise ValueError("关键词格式错误")
    index = 0
    for section in data["sections"]:
        if set(section) != {"start_time", "end_time", "text"} or not section["text"].strip():
            raise ValueError("加工段字段或正文错误")
        start, end = (round(1000 * section[key]) for key in ("start_time", "end_time"))
        if index >= len(cues) or cues[index][0] != start or end <= start:
            raise ValueError(f"第 {index+1} 个原段起点不匹配")
        if one_to_one and cues[index][1] != end:
            raise ValueError(f"第 {index+1} 个加工段必须对应一条原字幕")
        while index < len(cues) and cues[index][1] < end:
            index += 1
        if index == len(cues) or cues[index][1] != end:
            raise ValueError("加工段终点不匹配")
        index += 1
    if index != len(cues):
        raise ValueError("原段未全部覆盖")
    if expected_body is not None:
        expected = expected_body.read_text(encoding="utf-8-sig")
        if "".join(section["text"] for section in data["sections"]) != expected:
            raise ValueError("加工段拼接与已复核正文不一致")
    issues = _REVIEW_ISSUES.validate_python(data.get("review_issues", []))
    if any(issue.start_ms < cues[0][0] or issue.end_ms > cues[-1][1] for issue in issues):
        raise ValueError("待审核事项越出原稿时间范围")
    return len(data["sections"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("srt", type=Path)
    parser.add_argument("processed", type=Path)
    parser.add_argument("bvid")
    parser.add_argument("cid", type=int)
    parser.add_argument("--duration", type=float)
    parser.add_argument("--one-to-one", action="store_true", help="逐条核对原字幕的起止毫秒")
    parser.add_argument("--expected-body", type=Path, help="独立复核后保存的完整正文，不含分段分隔符")
    print(validate(**vars(parser.parse_args())))
