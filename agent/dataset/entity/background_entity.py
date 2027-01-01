"""定义冻结数据集伴生客观背景快照（`scenario_background/`）的领域实体与枚举模型。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum


class BackgroundDocType(StrEnum):
    """客观背景白名单文档类别枚举。"""

    #: 交易所法定定期财报原件 PDF。
    FINANCIAL_REPORT = "financial_report"
    #: 交易所法定重大公告原件 PDF。
    ANNOUNCEMENT = "announcement"


@dataclass(frozen=True)
class BackgroundCompanyEntryEntity:
    """单期背景总表（`manifest.json`）中的单家公司目录项实体。"""

    #: 场景库全局唯一公司整数 ID。
    company_id: int
    #: 公司场景目录名（如 `0003_wan_ke_a`）。
    dir_name: str
    #: 公司标准中文简称。
    canonical_name: str
    #: 历史名称或别名元组。
    aliases: tuple[str, ...]
    #: 截至该期 `as_of` 已活跃上市的证券标识元组（如 `("SZSE.000002", "HKEX.02202")`）。
    active_markets: tuple[str, ...]
    #: 相对当前期目背景目录的公司详细文件路径（如 `companies/0003_wan_ke_a.json`）。
    file: str


@dataclass(frozen=True)
class BackgroundAllowedDocEntity:
    """单期背景白名单中受时间锁与 SHA-256 锚定的单个本地 PDF 引用实体。"""

    #: 语义化文档唯一句柄（如 `fr:SSE.600900:2021-04-30:2020-12-31_FY`）。
    doc_id: str
    #: 所属公司整数 ID。
    company_id: int
    #: 所属上市证券标识。
    security_id: str
    #: 文档类别枚举（财报或公告）。
    doc_type: BackgroundDocType
    #: 交易所公开披露日期（必须满足 `published_at <= as_of`）。
    published_at: date
    #: 相对工作区根目录的本地 PDF 原件路径（仅服务端内部使用，绝不外泄给盲测子代理）。
    local_pdf_path: str
    #: 本地 PDF 原件完整字节的 64 位小写 SHA-256 摘要。
    pdf_sha256: str


@dataclass(frozen=True)
class BackgroundManifestEntity:
    """单期视频（以 `(bvid, cid)` 为物理主键）的客观背景快照总表聚合根。"""

    #: 外部视频投稿标识（如 B 站 BV 号）。
    bvid: str
    #: 分 P 标识（如 B 站 CID）。
    cid: str
    #: 原始投稿标题（盲测作答侧严禁外泄）。
    video_title: str
    #: 资料原始发布时间戳。
    published_at: datetime
    #: 本期客观背景严格冻结的观测截止日期（Point-in-Time 时间锁上限）。
    as_of: date
    #: 背景快照生成时间。
    generated_at: datetime
    #: 本期关联的全部公司目录项元组。
    companies: tuple[BackgroundCompanyEntryEntity, ...]
    #: 本期授权可查的本地 PDF 白名单字典（以 `doc_id` 为键）。
    allowed_docs: dict[str, BackgroundAllowedDocEntity]
    #: 本期提及但尚未登记入场景库的海外/美股公司名称元组（如苹果公司、特斯拉、滴滴出行）。
    unregistered_companies: tuple[str, ...] = ()

    def find_company(self, query: str) -> BackgroundCompanyEntryEntity | None:
        """按公司整数 ID、标准简称、别名或上市证券代码在当期白名单公司中定位唯一匹配项。

        :param query: 公司 ID 字符串、中文简称、别名、证券代码或标准证券标识。
        :returns: 匹配的公司目录项实体；未命中时返回 None。
        """
        cleaned = query.strip()
        if not cleaned:
            return None
        lower_q = cleaned.lower()

        # 1. 精确匹配 company_id 或标准证券标识/代码
        for entry in self.companies:
            if str(entry.company_id) == cleaned:
                return entry
            for sec_id in entry.active_markets:
                if sec_id.lower() == lower_q or sec_id.split(".")[-1].lower() == lower_q:
                    return entry

        # 2. 精确匹配标准简称、别名或目录名
        for entry in self.companies:
            if entry.canonical_name.lower() == lower_q or entry.dir_name.lower() == lower_q:
                return entry
            if any(alias.lower() == lower_q for alias in entry.aliases):
                return entry

        # 3. 子串回退匹配
        for entry in self.companies:
            if lower_q in entry.canonical_name.lower() or any(
                lower_q in alias.lower() for alias in entry.aliases
            ):
                return entry
        return None


@dataclass(frozen=True)
class MarketDataRefEntity:
    """单只证券在 `data/scenario/` 本地行情真源中的可用范围索引（零冗余 K 线拷贝）。"""

    #: 该证券本地可用最早交易日；无行情时为空。
    earliest_trade_date: date | None
    #: 截至 `as_of` 本地可用最晚交易日；无行情时为空。
    latest_trade_date: date | None
    #: 截至 `as_of` 可用日线总数。
    bars_count_up_to_as_of: int
    #: 截至 `as_of` 已生效除权除息事件数。
    corporate_actions_count_up_to_as_of: int


@dataclass(frozen=True)
class BackgroundReportMetaEntity:
    """公司背景子文件中的单条财报元数据实体（不暴露本地硬盘路径）。"""

    #: 若有本地原件 PDF 则指向白名单句柄，否则为空。
    doc_id: str | None
    #: 交易所披露日期。
    published_at: date
    #: 财报报告期截止日。
    period_end: date
    #: 财报类型标识（如 `FY`/`HY`/`Q1`/`Q3`）。
    report_type: str
    #: 财报官方标题。
    title: str
    #: 数据来源标识（如 `cninfo`/`hkex`）。
    source: str
    #: 官方原始披露链接。
    source_url: str | None


@dataclass(frozen=True)
class BackgroundAnnouncementMetaEntity:
    """公司背景子文件中的单条法定公告元数据实体（不暴露本地硬盘路径）。"""

    #: 若已归档本地 PDF 原件则指向白名单句柄，否则为空。
    doc_id: str | None
    #: 交易所公告唯一标识。
    announcement_id: str
    #: 公告披露日期。
    published_at: date
    #: 公告精确发布时间字符串（若有）。
    published_datetime: str | None
    #: 公告分类编码（如 `ma_restructuring`/`dividend_notice`/`other`）。
    category: str
    #: 公告官方标题。
    title: str
    #: 数据来源标识。
    source: str


@dataclass(frozen=True)
class BackgroundListingHistoryEntity:
    """背景快照中经 `as_of` 裁切的 CRSP 风格挂牌历史切片实体。"""

    security_id: str
    exchange: str
    code: str
    short_name: str
    segment: str | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    change_reason: str | None = None


@dataclass(frozen=True)
class MarketBackgroundEntity:
    """单个上市市场在某期观测时点下的索引背景实体。"""

    #: 标准上市证券标识（如 `SZSE.000002`）。
    security_id: str
    #: 交易所编码（如 `SSE`/`SZSE`/`HKEX`/`BSE`）。
    exchange: str
    #: 证券代码。
    code: str
    #: 交易币种（如 `CNY`/`HKD`）。
    currency: str
    #: 指向本地客观行情真源的范围索引。
    market_data_ref: MarketDataRefEntity
    #: 截至 `as_of` 的近期财报目录元组。
    financial_reports: tuple[BackgroundReportMetaEntity, ...]
    #: 截至 `as_of` 的近期法定公告目录元组。
    announcements: tuple[BackgroundAnnouncementMetaEntity, ...]
    #: ISO 10383 板块枚举编码（如 `SSE_MAIN`/`BSE_MAIN`）。
    market_segment: str | None = None
    #: 截至 `as_of` 可见的 CRSP 挂牌历史切片元组。
    listing_history: tuple[BackgroundListingHistoryEntity, ...] = ()
    #: 跨板块转板前驱证券标识。
    predecessor_security_id: str | None = None
    #: 跨板块转板后继证券标识（未来未生效转板已置空）。
    successor_security_id: str | None = None


@dataclass(frozen=True)
class CompanyBackgroundEntity:
    """单家公司在某期观测时点下的客观背景索引实体。"""

    #: 外部视频投稿标识。
    bvid: str
    #: 分 P 标识。
    cid: str
    #: 观测截止日期。
    as_of: date
    #: 场景库全局唯一公司整数 ID。
    company_id: int
    #: 公司场景目录名。
    dir_name: str
    #: 公司标准中文简称。
    canonical_name: str
    #: 公司别名元组。
    aliases: tuple[str, ...]
    #: 该公司截至 `as_of` 活跃的各上市市场背景元组。
    markets: tuple[MarketBackgroundEntity, ...]


@dataclass(frozen=True)
class PdfTocEntryEntity:
    """PDF 内嵌书签目录单条大纲项实体。"""

    #: 大纲层级（1 基）。
    level: int
    #: 章节标题。
    title: str
    #: 目标页码（1 基）。
    page: int


@dataclass(frozen=True)
class PdfInfoEntity:
    """受控 PDF 原件的总页数、书签目录与封面摘要实体。"""

    #: 文档句柄。
    doc_id: str
    #: 总页数。
    total_pages: int
    #: 书签目录元组（最多 200 项）。
    toc: tuple[PdfTocEntryEntity, ...]
    #: 无书签目录时附带的第 1 页前 400 字封面摘要。
    cover_preview: str


@dataclass(frozen=True)
class PdfSearchHitEntity:
    """PDF 关键词检索单条命中结果实体。"""

    #: 命中页码（1 基）。
    page: int
    #: 命中位置前后局部上下文摘录。
    snippet: str


@dataclass(frozen=True)
class PdfSearchResultEntity:
    """PDF 关键词检索结果聚合实体。"""

    #: 文档句柄。
    doc_id: str
    #: 检索关键词。
    query: str
    #: 文档总页数。
    total_pages: int
    #: 命中结果元组。
    hits: tuple[PdfSearchHitEntity, ...]


@dataclass(frozen=True)
class PdfPageContentEntity:
    """PDF 单页提取正文实体。"""

    #: 1 基页码。
    page: int
    #: 提取的纯文本内容。
    text: str


@dataclass(frozen=True)
class PdfPagesEntity:
    """受控分页读取返回的多页 PDF 正文聚合实体。"""

    #: 文档句柄。
    doc_id: str
    #: 文档总页数。
    total_pages: int
    #: 实际起始页码（1 基）。
    start_page: int
    #: 实际结束页码（1 基）。
    end_page: int
    #: 是否触发单次字符上限截断。
    truncated: bool
    #: 按页码升序排列的正文元组。
    pages: tuple[PdfPageContentEntity, ...]
