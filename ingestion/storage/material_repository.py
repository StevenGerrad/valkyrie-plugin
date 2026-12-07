"""规定采集资料的同步只读仓储接口。"""

from typing import Protocol

from ingestion.entity.processed_material import ProcessedMaterialEntity, ProcessedMaterialEntry


class MaterialRepository(Protocol):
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
