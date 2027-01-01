"""定义数字人演化代际版本（Generation）与多层知识血缘增量补丁的领域实体。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class ProvenanceNodeLayer(StrEnum):
    """数字人层次化知识架构中的节点层级枚举。"""

    #: L1 顶层全局主干分流流程图节点（通常对应 `F-*`）。
    L1_FLOW = "L1_FLOW"
    #: L2 中层专题业务判断子流程节点（通常对应 `W-*`）。
    L2_WORKFLOW = "L2_WORKFLOW"
    #: L3 底层分支判据与边界细则节点（通常对应 `R-*`）。
    L3_RULE = "L3_RULE"

    @classmethod
    def infer_from_node_id(cls, node_id: str) -> ProvenanceNodeLayer:
        """按标准节点编码前缀（`F-` / `W-` / `R-`）推断默认知识层级。

        :param node_id: 知识节点唯一标识。
        :returns: 对应的层级枚举。
        :raises ValueError: 节点前缀不在 `F-`、`W-`、`R-` 范围内时抛出。
        """
        if node_id.startswith("F-"):
            return cls.L1_FLOW
        if node_id.startswith("W-"):
            return cls.L2_WORKFLOW
        if node_id.startswith("R-"):
            return cls.L3_RULE
        raise ValueError(f"无法从节点标识推断知识层级（需以 F-/W-/R- 开头）：{node_id}")


@dataclass(frozen=True)
class ProvenanceSourceAnchor:
    """指向底层原始训练资料片段的物理溯源证据锚点。"""

    #: 跨渠道统一的物理资料来源标识（如 `bilibili:BV1ev411p7Qr:350506608`）。
    ref: str
    #: 资料内部的区间定位符（如 `t=176.5-334.4`）。
    locator: str
    #: 资料原始发布日期（如 `2021-06-07`）。
    published_date: str
    #: 可选简短证据归因备注（`<= 40` 字，说明该片段支撑哪条核心判断）。
    claim_note: str = ""


@dataclass(frozen=True)
class ProvenanceNodeUpsertEntity:
    """训练子代理在单步提交的对单个知识节点的增量新增或更新指令。"""

    #: 知识节点唯一标识（如 `F-MASTER-01`、`W-EVT-01`、`R-VAL-01`）。
    node_id: str
    #: 节点简短中文标题；更新既有节点且标题未变时可为空。
    title: str | None = None
    #: 显式指定的节点层级；为空时保留既有层级或按前缀自动推断。
    layer: ProvenanceNodeLayer | None = None
    #: 该上层/中层节点直接依赖或汇总的下级知识节点 ID 元组；为空（None）时保留既有派生边。
    derived_from: tuple[str, ...] | None = None
    #: 本步为该节点新补充的底层原始资料溯源锚点元组（自动与历史锚点去重合并）。
    new_sources: tuple[ProvenanceSourceAnchor, ...] = ()


@dataclass(frozen=True)
class ProvenanceSplitEntity:
    """训练子代理在全局重构中将单条臃肿规则拆分为多条原子规则的血缘流转指令。"""

    #: 被拆分重构的既有源知识节点 ID。
    source_id: str
    #: 拆分后产出的两个或多个目标知识节点 ID 元组（允许包含原 `source_id` 继续沿用）。
    into_ids: tuple[str, ...]


@dataclass(frozen=True)
class ProvenanceMergeEntity:
    """训练子代理在全局重构中将多个旧节点合并归入目标节点的血缘继承指令。"""

    #: 合并后保留或新建的目标知识节点 ID。
    target_id: str
    #: 被吸收淘汰的一个或多个旧知识节点 ID 元组（其历史视频证据将无损合并至目标节点）。
    merged_from_ids: tuple[str, ...]


@dataclass(frozen=True)
class ProvenancePatchEntity:
    """训练子代理在封存候选快照时提交的免全量加载溯源图增量变更包。"""

    #: 本步新增或更新的知识节点溯源条目元组。
    upserts: tuple[ProvenanceNodeUpsertEntity, ...] = ()
    #: 本步全局重构中将单条复合规则拆解为多条原子规则的指令元组。
    splits: tuple[ProvenanceSplitEntity, ...] = ()
    #: 本步全局整合中执行的节点合并与证据过户指令元组。
    merges: tuple[ProvenanceMergeEntity, ...] = ()
    #: 本步经内生全局自我回归确认淘汰删除的废弃节点 ID 元组。
    deleted_node_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class GenerationVersionEntity:
    """单次训练步封存或正式晋升的数字人版本元数据实体，实现 `GenerationIndex`。"""

    #: 版本唯一标识（如 `v0001`）。
    generation_id: str
    #: 派生出本版本的父代版本号元组（首步冷启动为空元组；未来群体演化支持多父代）。
    parent_ids: tuple[str, ...]
    #: 产出本版本的 1 基训练步号。
    trained_step: int
    #: 本步新增、修订或时态改判的核心知识摘要。
    change_summary: str
    #: 版本封存创建时间。
    created_at: datetime

    def get_generation_index(self) -> str:
        """读取数字人版本号标识。

        :returns: 版本唯一 ID。
        """
        return self.generation_id
