"""规定采集资料的同步只读仓储接口。"""

from dataclasses import dataclass
from typing import Protocol, TypeVar

from ingestion.entity.material import MaterialContentType, MaterialEntity, MaterialEntry
from ingestion.entity.platform import Platform
from ingestion.entity.processed_material import ProcessedMaterialEntity, ProcessedMaterialEntry

MaterialT = TypeVar("MaterialT", bound=MaterialEntity, covariant=True)


@dataclass(frozen=True)
class SeriesEntrySlice:
    """按目录顺序截取的索引项以及翻页所需的位置和版本。"""

    #: 本页目录项，正文在单份读取时加载。
    entries: list[MaterialEntry]
    #: 首项在当前目录中的零基位置。
    first_position: int
    #: 当前目录顺序与索引项的版本摘要。
    revision: str


class MaterialRepository(Protocol[MaterialT]):
    """同步读取指定渠道与类型的目录和单份领域实体。"""

    def list_entries(
        self, avatar_id: int, platform: Platform, content_type: MaterialContentType, *,
        series_id: str | None, after_position: int | None, limit: int, expected_revision: str | None = None,
    ) -> SeriesEntrySlice:
        """按目录或系列顺序截取资料索引项。

        :param avatar_id: 本地数字人 ID。
        :param platform: 来源渠道。
        :param content_type: 正文类型。
        :param series_id: 指定系列 ID，空值读取全量目录。
        :param after_position: 上页末项的位置，首次读取为空。
        :param limit: 读取项数上限。
        :param expected_revision: 上一页的目录版本，首次读取为空。
        :returns: 目录项、位置和当前版本。
        :raises LookupError: 渠道不支持此类型、系列未知或游标已失效。
        :raises OSError: 索引或系列无法读取。
        """
        ...

    def get_by_id(
        self, avatar_id: int, platform: Platform, content_type: MaterialContentType, material_id: int,
    ) -> MaterialT | None:
        """在所选渠道内定位并读取单份资料。

        :param avatar_id: 本地数字人 ID。
        :param platform: 来源渠道。
        :param content_type: 正文类型。
        :param material_id: 渠道内的资料 ID。
        :returns: 单份资料，查无匹配或尚未可读时为空。
        :raises LookupError: 渠道不支持此类型。
        :raises OSError: 资料索引或正文无法读取。
        """
        ...


class ProcessedSubtitleRepository(Protocol):
    """供服务查询目录及指定一期的加工稿。"""

    def list_processed_entries(
        self, author_id: int, *, after_id: int | None, limit: int, series_id: str | None = None,
    ) -> list[ProcessedMaterialEntry]:
        """按投稿时间与分 P 顺序查询已登记加工稿的目录。

        :param author_id: 本地数字人 ID。
        :param after_id: 上一页末项的 ID，首次查询为空。
        :param limit: 本次最多读取的索引条数。
        :returns: 当前博主的目录记录。
        """
        ...

    def get_processed_by_id(self, author_id: int, material_id: int) -> ProcessedMaterialEntity | None:
        """读取属于指定数字人的单份加工稿。

        :param author_id: 本地数字人 ID。
        :param material_id: 目标资料 ID。
        :returns: 加工稿实体；未知、归属不匹配或尚未加工时为空。
        """
        ...
