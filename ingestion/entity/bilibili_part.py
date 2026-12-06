"""Bilibili 分 P 的加工稿和目录项。"""

from pydantic import BaseModel, Field

from .processed_material import ProcessedMaterialEntity, ProcessedMaterialEntry


class BilibiliPartFields(BaseModel, frozen=True):
    """索引中用于识别分 P 的信息，历史资料中未知的字段为空。"""

    #: 投稿的 BV 号。
    bvid: str
    #: 分 P 的内容编号。
    cid: int | None = Field(default=None, gt=0)
    #: 从 1 开始的分 P 顺序。
    page: int | None = Field(default=None, gt=0)
    #: 平台分 P 标题。
    part_title: str | None = None
    #: 分 P 时长（秒）。
    duration_seconds: int | None = Field(default=None, ge=0)


class BilibiliPartEntity(ProcessedMaterialEntity):
    """一份 Bilibili 分 P 对应的加工稿。"""

    #: 加工稿所属的投稿与分 P。
    part: BilibiliPartFields


class BilibiliPartEntry(ProcessedMaterialEntry):
    """从索引读取的 Bilibili 分 P 目录项。"""

    #: 索引中登记的投稿与分 P。
    part: BilibiliPartFields
