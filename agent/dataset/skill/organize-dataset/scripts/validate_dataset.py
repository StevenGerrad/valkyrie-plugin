"""校验判断数据集并按需发布到对应分 P 的目录。"""

import argparse
import hashlib
import re
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter

from core.file import atomic, read_json
from ingestion.storage.impl.local_file.workspace import workspace_path, write_lock
from scenario_chunks import assemble


NonBlankText = Annotated[str, StringConstraints(pattern=r"\S")]
Seconds = Annotated[float, Field(ge=0, allow_inf_nan=False)]
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class SceneInterval(BaseModel):
    """在同一分 P 内定位一个完整的场景块。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    #: 场景块起点，单位为视频秒。
    start_time: Seconds
    #: 场景块终点，单位为视频秒。
    end_time: Seconds


class OriginalText(SceneInterval):
    """保存给定场景块内的一段连续原文。"""

    #: 按场景稿原样摘录的文字。
    text: NonBlankText


class SceneChunk(OriginalText):
    """表示用于制题的正式四字段场景块。"""

    #: 公司名称或非公司场景标签。
    key: NonBlankText


class Judgment(BaseModel):
    """保存作者的简短结论、可读概括及原话。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    #: 简短判断，保留有实质影响的限定。
    conclusion: NonBlankText
    #: 对作者判断和理由的忠实概括。
    text: NonBlankText
    #: 支持判断和理由的原话及出处。
    original_text: Annotated[list[OriginalText], Field(min_length=1)]


class ScoringPoint(BaseModel):
    """表示一项可单独核对的评分语义及其出处。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    #: 结论点或理由点。
    type: Literal["conclusion", "reason"]
    #: 可判分的判断或理由。
    text: NonBlankText
    #: 支持此评分点的一个或多个完整场景块区间。
    evidence: Annotated[list[SceneInterval], Field(min_length=1)]


class Sample(BaseModel):
    """表示可独立回答的一道判断题。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    #: 给作答者的完整题面。
    question: NonBlankText
    #: 用于学习、审阅与评分的作者判断。
    judgment: Judgment
    #: 单个结论点及可用的理由点。
    scoring_points: Annotated[list[ScoringPoint], Field(min_length=1)]


class Dataset(BaseModel):
    """保存同一分 P 的正式判断数据集。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    #: 当前文件格式版本。
    schema_version: Annotated[int, Field(ge=1, le=1)]
    #: 制题所用正式场景稿的完整文件摘要。
    scenario_sha256: Sha256
    #: 本期题目，已完整审核且无合格题目时为空。
    samples: list[Sample]


_SCENES = TypeAdapter(Annotated[list[SceneChunk], Field(min_length=1)])

_GUESS_STOCK_RE = re.compile(
    r"(该标的是哪家公司|流向了哪只标的|追买了一只.{0,12}哪|买了什么股票|卖了什么股票|买了哪只|卖了哪只)"
)
_RELATIVE_TIME_RE = re.compile(r"(当日|当天|第\d+日投资记录)")
_DATE_ANCHOR_RE = re.compile(r"(20\d{2}|(?:1[0-2]|[1-9])月)")


def _validate_question_quality(
    number: int, question: str, *, allow_relative_time: bool = False
) -> None:
    """检查题面是否存在多问拼盘、猜标的回忆或缺少时间锚点的问题。"""
    q_marks = question.count("？") + question.count("?")
    if q_marks >= 3:
        raise ValueError(f"第 {number} 题包含过多子问（{q_marks} 个问号），请拆分为独立判断任务")
    if _GUESS_STOCK_RE.search(question):
        raise ValueError(
            f"第 {number} 题疑似“猜标的/操作回忆”题，请改写为给出标的与前提的独立判断任务"
        )
    if not allow_relative_time and _RELATIVE_TIME_RE.search(question) and not _DATE_ANCHOR_RE.search(question):
        raise ValueError(
            f"第 {number} 题含相对时间表述但缺少具体年月锚点，请结合视频发布日期补全时间前提（如确属通用语境可传 --allow-relative-time）"
        )


def validate_dataset(
    scenario_bytes: bytes, dataset_bytes: bytes, *, allow_relative_time: bool = False
) -> int:
    """核对候选数据集及其直接引用的完整场景块。

    :param scenario_bytes: 正式场景稿的原始字节。
    :param dataset_bytes: 待验数据集的原始字节。
    :returns: 验收通过的样本数。
    :raises ValueError: 字段、场景版本、定位或原文不符。
    """
    chunks = _SCENES.validate_json(scenario_bytes)
    dataset = Dataset.model_validate_json(dataset_bytes)
    if dataset.scenario_sha256 != hashlib.sha256(scenario_bytes).hexdigest():
        raise ValueError("场景稿版本已变化，请复核题目、原话和引用区间")

    texts = {}
    for chunk in chunks:
        interval = (chunk.start_time, chunk.end_time)
        if chunk.start_time >= chunk.end_time or interval in texts:
            raise ValueError(f"场景块的区间无效或重复：{interval}")
        texts[interval] = chunk.text

    questions = set()
    for number, sample in enumerate(dataset.samples, 1):
        question = "".join(sample.question.split())
        if question in questions:
            raise ValueError(f"第 {number} 题的题面重复")
        questions.add(question)
        _validate_question_quality(
            number, sample.question, allow_relative_time=allow_relative_time
        )
        if sum(point.type == "conclusion" for point in sample.scoring_points) != 1:
            raise ValueError(f"第 {number} 题须有一个结论评分点")
        for quote in sample.judgment.original_text:
            interval = (quote.start_time, quote.end_time)
            if quote.text not in texts.get(interval, ""):
                raise ValueError(f"第 {number} 题的原话无法在对应场景块读回：{interval}")
        for point in sample.scoring_points:
            for span in point.evidence:
                interval = (span.start_time, span.end_time)
                if interval not in texts:
                    raise ValueError(f"第 {number} 题的评分点区间与场景块不符：{interval}")
    return len(dataset.samples)


def publish_dataset(
    scenario: Path,
    candidate: bytes,
    previous_sha256: str | None,
    *,
    allow_relative_time: bool = False,
) -> tuple[Path, int]:
    """从工作区根目录发布候选稿，并从正式路径重新校验。

    :param scenario: 用户指定分 P 的正式场景稿路径。
    :param candidate: 已复核候选稿的原始字节。
    :param previous_sha256: 计划替换的正式稿摘要，首次发布时为空。
    :returns: 正式路径和读回通过的样本数。
    :raises ValueError: 输入已变化、场景稿未对回加工稿或路径无效。
    :raises OSError: 读取、加锁或写入失败。
    """
    data = Path("data").resolve()
    scenario = workspace_path(data, *scenario.absolute().relative_to(data).parts)
    if scenario.name != "chunk_by_scenario.json":
        raise ValueError("发布需读取正式 chunk_by_scenario.json")
    target = workspace_path(scenario.parent, "dataset.json")
    processed = workspace_path(scenario.parent, "processed.json")

    with write_lock():
        scenario_bytes = scenario.read_bytes()
        validate_dataset(scenario_bytes, candidate, allow_relative_time=allow_relative_time)
        # 加工稿修订后可能尚未同步场景稿，发布前核对当前两稿。
        chunks = _SCENES.validate_json(scenario_bytes)
        assemble(read_json(processed)["sections"], [chunk.model_dump() for chunk in chunks], check_text=True)
        current = target.read_bytes() if target.exists() else None
        if current != candidate:
            current_sha256 = hashlib.sha256(current).hexdigest() if current is not None else None
            if current_sha256 != previous_sha256:
                raise ValueError("正式数据集已存在或版本已变化，请读回并核对待替换的摘要")
            atomic(target, candidate)
        published = target.read_bytes()
        if published != candidate:
            raise ValueError("正式数据集读回内容与候选稿不一致")
        return target, validate_dataset(
            scenario.read_bytes(), published, allow_relative_time=allow_relative_time
        )


def main() -> None:
    """处理单份候选或正式数据集的校验和发布。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", type=Path, help="对应的正式场景稿")
    parser.add_argument("dataset", type=Path, help="待校验的数据集或待发布的候选稿")
    parser.add_argument("--publish", action="store_true", help="校验并发布到场景稿所在目录")
    parser.add_argument("--replace-sha256", help="待替换的正式数据集摘要")
    parser.add_argument(
        "--allow-relative-time",
        action="store_true",
        help="允许题面保留未带具体年月的相对时间表述",
    )
    args = parser.parse_args()
    if args.replace_sha256 and not args.publish:
        parser.error("--replace-sha256 仅用于发布")
    try:
        candidate = args.dataset.read_bytes()
        if args.publish:
            path, count = publish_dataset(
                args.scenario,
                candidate,
                args.replace_sha256,
                allow_relative_time=args.allow_relative_time,
            )
            print(f"正式读回通过：{path}，共 {count} 道题")
        else:
            count = validate_dataset(
                args.scenario.read_bytes(),
                candidate,
                allow_relative_time=args.allow_relative_time,
            )
            print(f"校验通过：共 {count} 道题")
    except (KeyError, OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
