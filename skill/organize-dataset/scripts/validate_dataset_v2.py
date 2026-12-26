"""校验判断数据集 v2 并直接发布至 `dataset/<slug>/<dataset_id>/<BV>/<CID>/`（零写入 `data/`）。"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter

from core.file import ReentrantFileLock, atomic, contained_path, read_json
from scenario_chunks import assemble


NonBlankText = Annotated[str, StringConstraints(pattern=r"\S")]
Seconds = Annotated[float, Field(ge=0, allow_inf_nan=False)]
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]

#: 合法的冻结数据集标识正则，与 `LocalFrozenDatasetRepository` 保持一致。
DATASET_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,127}$")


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

    #: 简短判断，保留有实质影响的限定或条件分支。
    conclusion: NonBlankText
    #: 对作者判断、仓位/风控应对与理由的忠实概括。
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
    """表示可独立回答的一道实战决策判断题。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    #: 给作答者的完整题面。
    question: NonBlankText
    #: 用于学习、审阅与评分的作者判断。
    judgment: Judgment
    #: 单个结论点及可用的理由点。
    scoring_points: Annotated[list[ScoringPoint], Field(min_length=1)]


class Dataset(BaseModel):
    """保存同一分 P 的正式判断数据集（Schema v1，兼容 `agent/dataset` 仓储）。"""

    model_config = ConfigDict(extra="forbid", strict=True)

    #: 当前文件格式版本。
    schema_version: Annotated[int, Field(ge=1, le=1)]
    #: 制题所用正式场景稿的完整文件摘要。
    scenario_sha256: Sha256
    #: 本期题目，已完整审核且确无合格题目时为空。
    samples: list[Sample]


_SCENES = TypeAdapter(Annotated[list[SceneChunk], Field(min_length=1)])

_PUNCT_SPACE_RE = re.compile(r"[\s，。！？、；：,“”‘’（）()【】\[\]《》<>—\-,.!?;:'\"/\\]+")
_PRIVATE_WALLET_RE = re.compile(
    r"(该标的是哪家公司|流向了哪只标的|追买了一只.{0,12}哪|买了什么股票|卖了什么股票|"
    r"买了哪(?:些|几|两|只)|卖了哪(?:些|几|两|只)|为什么(?:他|博主|作者)没(?:有)?买|"
    r"投入(?:额|多少)|剩(?:余|下)多少(?:仓位|现金|元))"
)
_RELATIVE_TIME_RE = re.compile(r"(当日|当天|当时|近期|目前|最近|现阶段|第\d+日投资记录)")
_YEAR_ANCHOR_RE = re.compile(r"20\d{2}年?")
_STANCE_SPOILER_RE = re.compile(
    r"(?:博主|作者)(?:认为|觉得|担忧|担心|判断|看好|不看好|将其视作|把它视作|视作)"
)
_PRIVATE_PERMISSION_RE = re.compile(
    r"(交易权限不足|创业板未满|科创板未满|未开通.{0,4}权限)"
)


def _char_bigrams(text: str) -> set[str]:
    """提取去标点空白后的字符二元组集合，用于检测复述型结论与字面喂饭。

    :param text: 待提取的中文或混合文本。
    :returns: 字符 2-gram 集合。
    """
    cleaned = _PUNCT_SPACE_RE.sub("", text)
    if len(cleaned) < 2:
        return set()
    return {cleaned[i : i + 2] for i in range(len(cleaned) - 1)}


def _bigram_overlap(source: str, target: str) -> tuple[float, int]:
    """计算 `source` 字符 2-gram 落在 `target` 中的重合比例及分母大小。

    :param source: 待检测片段（如结论或理由评分点）。
    :param target: 参照文本（如题面）。
    :returns: `(重合比例, source 有效 2-gram 数量)`。
    """
    src_grams = _char_bigrams(source)
    if not src_grams:
        return 0.0, 0
    tgt_grams = _char_bigrams(target)
    return len(src_grams & tgt_grams) / len(src_grams), len(src_grams)


def _validate_sample_v2(
    number: int,
    sample: Sample,
    *,
    allow_relative_time: bool = False,
    allow_high_overlap: bool = False,
) -> None:
    """按 v2 数据集设计规范校验单道题的防泄露、去私账与内聚结构质量。

    :param number: 样本在当前分 P 内的 1-based 序号。
    :param sample: 已通过基础 Schema 校验的样本对象。
    :param allow_relative_time: 是否豁免相对时间表述必须携带年份锚点。
    :param allow_high_overlap: 是否豁免理由采分点与题面的高字面重合度拦截。
    :raises ValueError: 命中任一 v2 质量硬门禁。
    """
    question = sample.question
    q_marks = question.count("？") + question.count("?")
    if q_marks > 2:
        raise ValueError(
            f"第 {number} 题包含过多子问（{q_marks} 个问号），疑似跨无关话题拼盘，请拆分"
        )
    if _PRIVATE_WALLET_RE.search(question):
        raise ValueError(
            f"第 {number} 题疑似无前提“私人账户底账/盲猜标的”题，请剔除或改写为参数化投资者问诊"
        )
    if (
        not allow_relative_time
        and _RELATIVE_TIME_RE.search(question)
        and not _YEAR_ANCHOR_RE.search(question)
    ):
        raise ValueError(
            f"第 {number} 题含相对时间表述但缺少明确年份锚点（如 2021年6月），"
            "请结合视频发布日期补全时间前提（纯抽象通用方法定义题可传 --allow-relative-time）"
        )
    if ("博主" in question or "作者" in question) and "你" in question:
        raise ValueError(f"第 {number} 题在同一题面内混用“博主/作者”与“你”，请统一为中性投资者问诊视角")
    if _STANCE_SPOILER_RE.search(question):
        raise ValueError(f"第 {number} 题题面疑似直接剧透博主立场（如“博主认为...”），请撤回至评分点")

    conclusion_points = [p for p in sample.scoring_points if p.type == "conclusion"]
    if len(conclusion_points) != 1:
        raise ValueError(f"第 {number} 题须有且仅有 1 个结论评分点")

    for point in sample.scoring_points:
        if _PRIVATE_PERMISSION_RE.search(point.text):
            raise ValueError(
                f"第 {number} 题评分点混入不可观测的个人交易权限花絮（{point.text}），请剥离"
            )

    conc_overlap, conc_n = _bigram_overlap(conclusion_points[0].text, question)
    if conc_n >= 6 and conc_overlap >= 0.70:
        raise ValueError(
            f"第 {number} 题结论评分点与题面 2-gram 重合率过高（{conc_overlap:.2f}），疑似空洞复述题干"
        )

    if not allow_high_overlap:
        for idx, point in enumerate(sample.scoring_points, 1):
            if point.type != "reason":
                continue
            r_overlap, r_n = _bigram_overlap(point.text, question)
            if r_n >= 6 and r_overlap >= 0.55:
                raise ValueError(
                    f"第 {number} 题第 {idx} 条理由评分点与题面 2-gram 重合率过高（{r_overlap:.2f}），"
                    "疑似题面喂饭或特征预筛选泄题，请将定性理由撤回答案"
                )


def validate_dataset_v2(
    scenario_bytes: bytes,
    dataset_bytes: bytes,
    *,
    allow_relative_time: bool = False,
    allow_empty_samples: bool = False,
    allow_high_overlap: bool = False,
) -> int:
    """核对 v2 候选或正式数据集及其直接引用的完整场景块。

    :param scenario_bytes: 正式场景稿的原始字节。
    :param dataset_bytes: 待验数据集的原始字节。
    :param allow_relative_time: 是否允许相对时间词不带年份锚点。
    :param allow_empty_samples: 是否允许长场景稿（>=3,500 字）输出空样本列表。
    :param allow_high_overlap: 是否跳过理由评分点与题面高重合拦截。
    :returns: 验收通过的样本数。
    :raises ValueError: 字段、场景版本、定位、原文或 v2 质量门禁不符。
    """
    chunks = _SCENES.validate_json(scenario_bytes)
    dataset = Dataset.model_validate_json(dataset_bytes)
    if dataset.scenario_sha256 != hashlib.sha256(scenario_bytes).hexdigest():
        raise ValueError("场景稿版本已变化，请复核题目、原话和引用区间")

    total_chars = sum(len(chunk.text) for chunk in chunks)
    if total_chars >= 3500 and not dataset.samples and not allow_empty_samples:
        raise ValueError(
            f"来源场景稿共 {total_chars} 字但 samples 为空，疑似漏抽宏观/政策/方法论干货题"
            "（如已完整审阅确认确无实质判断，请显式传入 --allow-empty-samples）"
        )

    texts: dict[tuple[float, float], str] = {}
    for chunk in chunks:
        interval = (chunk.start_time, chunk.end_time)
        if chunk.start_time >= chunk.end_time or interval in texts:
            raise ValueError(f"场景块的区间无效或重复：{interval}")
        texts[interval] = chunk.text

    questions: set[str] = set()
    for number, sample in enumerate(dataset.samples, 1):
        normalized_q = "".join(sample.question.split())
        if normalized_q in questions:
            raise ValueError(f"第 {number} 题的题面重复")
        questions.add(normalized_q)
        _validate_sample_v2(
            number,
            sample,
            allow_relative_time=allow_relative_time,
            allow_high_overlap=allow_high_overlap,
        )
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


def resolve_scenario_identity(scenario: Path, data_root: Path) -> tuple[Path, str, str, str]:
    """校验场景稿路径位于受控 `data/` 目录内，并解析 `(受控路径, slug, bvid, cid)`。

    :param scenario: 来源场景稿路径。
    :param data_root: 已解析的 `data/` 根目录绝对路径。
    :returns: `(受控场景稿路径, slug, bvid, cid)` 四元组。
    :raises ValueError: 路径不在 `data/<slug>/.../materials/<bvid>/<cid>/chunk_by_scenario.json` 结构下。
    """
    rel_parts = scenario.resolve().relative_to(data_root).parts
    checked = contained_path(data_root, *rel_parts)
    if checked.name != "chunk_by_scenario.json":
        raise ValueError("发布需读取正式 chunk_by_scenario.json")
    if len(rel_parts) < 5 or rel_parts[-4] != "materials":
        raise ValueError(f"场景稿路径不符合 data/<slug>/.../materials/<BV>/<CID>/chunk_by_scenario.json：{checked}")
    slug = rel_parts[0]
    bvid = rel_parts[-3]
    cid = rel_parts[-2]
    return checked, slug, bvid, cid


def publish_dataset_v2(
    scenario: Path,
    candidate: bytes,
    previous_sha256: str | None,
    *,
    dataset_id: str = "dataset_v2",
    workspace_root: Path | None = None,
    allow_relative_time: bool = False,
    allow_empty_samples: bool = False,
    allow_high_overlap: bool = False,
) -> tuple[Path, int]:
    """校验 v2 候选稿并直接原子发布至 `dataset/<slug>/<dataset_id>/<BV>/<CID>/`。

    全程对 `data/` 保持只读，同步冻结拷贝当期 `chunk_by_scenario.json` 并落盘 `dataset.json`，
    最后从目标路径读回做二次完整性校验。

    :param scenario: 来源分 P 的正式场景稿路径（位于 `data/` 下）。
    :param candidate: 已复核候选稿的原始字节。
    :param previous_sha256: 计划替换的既有 `dataset.json` 摘要，首次发布时为 `None`。
    :param dataset_id: 目标数据集目录名，默认 `dataset_v2`。
    :param workspace_root: 工作区根目录，默认取当前工作目录。
    :param allow_relative_time: 是否允许相对时间词不带年份锚点。
    :param allow_empty_samples: 是否允许长场景稿空样本列表。
    :param allow_high_overlap: 是否跳过理由评分点高重合拦截。
    :returns: `(正式 dataset.json 路径, 读回通过的样本数)`。
    :raises ValueError: 参数非法、输入变化、场景稿与加工稿不一致或摘要冲突。
    :raises OSError: 读取、加锁或写入失败。
    """
    if not DATASET_ID_RE.match(dataset_id):
        raise ValueError(f"非法的 dataset_id：{dataset_id}")

    root = (workspace_root or Path.cwd()).resolve()
    data_root = (root / "data").resolve()
    dataset_root = (root / "dataset").resolve()

    checked_scenario, slug, bvid, cid = resolve_scenario_identity(scenario, data_root)
    processed = contained_path(data_root, *checked_scenario.parent.relative_to(data_root).parts, "processed.json")

    dataset_root.mkdir(parents=True, exist_ok=True)
    lock = ReentrantFileLock(dataset_root / ".write.lock")
    with lock.acquire():
        scenario_bytes = checked_scenario.read_bytes()
        validate_dataset_v2(
            scenario_bytes,
            candidate,
            allow_relative_time=allow_relative_time,
            allow_empty_samples=allow_empty_samples,
            allow_high_overlap=allow_high_overlap,
        )
        # 加工稿修订后可能尚未同步场景稿，发布前只读核对两稿一致性。
        chunks = _SCENES.validate_json(scenario_bytes)
        assemble(read_json(processed)["sections"], [chunk.model_dump() for chunk in chunks], check_text=True)

        target_dir = contained_path(dataset_root, slug, dataset_id, bvid, cid)
        target_sc = contained_path(dataset_root, slug, dataset_id, bvid, cid, "chunk_by_scenario.json")
        target_ds = contained_path(dataset_root, slug, dataset_id, bvid, cid, "dataset.json")

        current_ds = target_ds.read_bytes() if target_ds.exists() else None
        if current_ds != candidate:
            current_sha256 = hashlib.sha256(current_ds).hexdigest() if current_ds is not None else None
            if current_sha256 != previous_sha256:
                raise ValueError(
                    "目标 dataset_v2 文件已存在或版本已变化，请读回并传入 --replace-sha256 核对待替换摘要"
                )
            target_dir.mkdir(parents=True, exist_ok=True)
            atomic(target_sc, scenario_bytes)
            atomic(target_ds, candidate)
        elif not target_sc.exists() or target_sc.read_bytes() != scenario_bytes:
            target_dir.mkdir(parents=True, exist_ok=True)
            atomic(target_sc, scenario_bytes)

        published_sc = target_sc.read_bytes()
        published_ds = target_ds.read_bytes()
        if published_sc != scenario_bytes or published_ds != candidate:
            raise ValueError("正式 dataset_v2 读回内容与候选稿或来源场景稿不一致")
        count = validate_dataset_v2(
            published_sc,
            published_ds,
            allow_relative_time=allow_relative_time,
            allow_empty_samples=allow_empty_samples,
            allow_high_overlap=allow_high_overlap,
        )
        return target_ds, count


def main() -> None:
    """处理单份 v2 候选或正式数据集的校验与直写 `dataset/` 发布。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", type=Path, help="位于 data/ 下的来源正式场景稿")
    parser.add_argument("dataset", type=Path, help="待校验的 v2 候选稿或正式 dataset.json")
    parser.add_argument(
        "--publish",
        action="store_true",
        help="校验通过后直接原子发布至 dataset/<slug>/<dataset_id>/<BV>/<CID>/",
    )
    parser.add_argument(
        "--dataset-id",
        default="dataset_v2",
        help="目标数据集目录名，默认 dataset_v2",
    )
    parser.add_argument("--replace-sha256", help="待替换既有 dataset.json 的 SHA-256 摘要")
    parser.add_argument(
        "--allow-relative-time",
        action="store_true",
        help="允许纯抽象通用方法定义题不带具体年份锚点",
    )
    parser.add_argument(
        "--allow-empty-samples",
        action="store_true",
        help="允许 >=3,500 字的长场景稿在确认无实质判断后输出空 samples",
    )
    parser.add_argument(
        "--allow-high-overlap",
        action="store_true",
        help="豁免理由评分点与题面 2-gram 高重合度检查",
    )
    args = parser.parse_args()
    if args.replace_sha256 and not args.publish:
        parser.error("--replace-sha256 仅用于 --publish 发布模式")
    try:
        candidate = args.dataset.read_bytes()
        if args.publish:
            path, count = publish_dataset_v2(
                args.scenario,
                candidate,
                args.replace_sha256,
                dataset_id=args.dataset_id,
                allow_relative_time=args.allow_relative_time,
                allow_empty_samples=args.allow_empty_samples,
                allow_high_overlap=args.allow_high_overlap,
            )
            print(f"dataset_v2 正式读回通过：{path}，共 {count} 道题")
        else:
            count = validate_dataset_v2(
                args.scenario.read_bytes(),
                candidate,
                allow_relative_time=args.allow_relative_time,
                allow_empty_samples=args.allow_empty_samples,
                allow_high_overlap=args.allow_high_overlap,
            )
            print(f"dataset_v2 校验通过：共 {count} 道题")
    except (KeyError, OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
