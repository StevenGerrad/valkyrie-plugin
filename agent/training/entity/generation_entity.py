"""定义数字人演化代际版本（Generation）的领域实体。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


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
