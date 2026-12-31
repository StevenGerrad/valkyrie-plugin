"""定义冻结数据集伴生客观背景快照（`scenario_background/`）及受控 PDF 分页读取的同步只读仓储接口。"""

from typing import Protocol

from agent.common.index import ResolvedAvatarIndex
from agent.dataset.entity.background_entity import (
    BackgroundManifestEntity,
    CompanyBackgroundEntity,
    PdfInfoEntity,
    PdfPagesEntity,
    PdfSearchResultEntity,
)


class ScenarioBackgroundRepository(Protocol):
    """严格以 `(avatar_slug, bvid, cid)` 为物理主键，只读访问客观背景索引及三道铁闸受控 PDF 原件。"""

    def has_background(
        self, avatar: ResolvedAvatarIndex, bvid: str, cid: str,
    ) -> bool:
        """轻量探测指定视频分 P 是否已落盘 `schema_version=2` 客观背景快照。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param bvid: 视频投稿标识。
        :param cid: 分 P 标识。
        :returns: 存在背景总表返回 True，否则返回 False。
        """
        ...

    def get_manifest(
        self, avatar: ResolvedAvatarIndex, bvid: str, cid: str,
    ) -> BackgroundManifestEntity | None:
        """读取并校验单期视频的客观背景总表（`manifest.json`）。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param bvid: 视频投稿标识。
        :param cid: 分 P 标识。
        :returns: 校验通过的背景总表实体；该期尚未生成背景时返回 None。
        :raises OSError: 总表损坏、归属锚点不符或存在 `published_at > as_of` 时间锁违规。
        """
        ...

    def get_company_background(
        self,
        avatar: ResolvedAvatarIndex,
        manifest: BackgroundManifestEntity,
        company_file: str,
    ) -> CompanyBackgroundEntity:
        """加载并校验单家公司的客观背景索引子文件（`companies/<dir_name>.json`）。

        :param avatar: 已核验携带 `slug` 的数字人身份索引。
        :param manifest: 所属视频的已校验总表实体。
        :param company_file: 总表中记录的公司相对子文件路径。
        :returns: 单家公司客观背景索引实体。
        :raises OSError: 子文件缺失、损坏、锚点不一致或引用了不在白名单内的 `doc_id`。
        """
        ...

    def get_pdf_info(
        self, manifest: BackgroundManifestEntity, doc_id: str,
    ) -> PdfInfoEntity:
        """经白名单、时间锁与 SHA-256 三道铁闸核验后，读取目标 PDF 的总页数与书签目录。

        :param manifest: 所属视频的已校验总表实体。
        :param doc_id: 白名单文档句柄。
        :returns: PDF 页数、目录与封面摘要实体。
        :raises LookupError: `doc_id` 不在当前视频白名单内。
        :raises OSError: 路径越界、PDF 缺失、SHA-256 不匹配或时间锁违规。
        """
        ...

    def search_pdf(
        self,
        manifest: BackgroundManifestEntity,
        doc_id: str,
        query: str,
        *,
        max_hits: int = 15,
    ) -> PdfSearchResultEntity:
        """经三道铁闸核验后，在目标 PDF 内按关键词检索命中页码与局部上下文摘录。

        :param manifest: 所属视频的已校验总表实体。
        :param doc_id: 白名单文档句柄。
        :param query: 检索关键词。
        :param max_hits: 最多返回命中条数（1~30）。
        :returns: PDF 检索结果实体。
        :raises LookupError: `doc_id` 不在白名单内。
        :raises ValueError: 关键词为空白。
        :raises OSError: 路径越界、文件缺失或 SHA-256 不匹配。
        """
        ...

    def read_pdf_pages(
        self,
        manifest: BackgroundManifestEntity,
        doc_id: str,
        *,
        start_page: int,
        end_page: int,
    ) -> PdfPagesEntity:
        """经三道铁闸核验后，按页码区间分页读取 PDF 正文（单次硬上限 10 页 / 32,000 字符）。

        :param manifest: 所属视频的已校验总表实体。
        :param doc_id: 白名单文档句柄。
        :param start_page: 1 基起始页码（含）。
        :param end_page: 1 基结束页码（含）。
        :returns: 分页 PDF 正文实体。
        :raises LookupError: `doc_id` 不在白名单内。
        :raises ValueError: 页码范围非法或超过单次 10 页硬上限。
        :raises OSError: 路径越界、文件缺失或 SHA-256 不匹配。
        """
        ...
