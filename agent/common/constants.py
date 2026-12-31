"""定义跨 `agent/dataset` 与 `agent/training` 共享的领域基础常量。"""

from __future__ import annotations

#: 冻结数据集段落与回归题池共用的非特定公司通用主题标签集合。
GENERIC_TOPIC_KEYS: frozenset[str] = frozenset({"其他", "其他内容", "账户复盘", ""})
