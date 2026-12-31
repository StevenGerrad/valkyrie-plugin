"""定义场景知识库中的公司、上市证券及 CRSP 风格挂牌变更历史不可变领域实体。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from scenario.common.enums import Currency, ListingChangeReason, MarketSegment
from scenario.common.index import SecurityCoord, SecurityIndex


@dataclass(frozen=True)
class ListingHistoryEntry:
    """参考 CRSP `DSENAMES` 标准的单段证券挂牌历史切片（记录某时间窗内生效的代码、简称与板块）。"""

    #: 该历史时间切片内生效的交易所与证券代码坐标。
    coord: SecurityCoord
    #: 该历史时间切片内对外展示的证券简称（如“银亿股份”或“山子高科”）。
    short_name: str
    #: 该时间切片内所属市场板块枚举（参考 ISO 10383 Segment MIC），缺失时为空。
    segment: MarketSegment | None = None
    #: 该切片生效起始日（含当天），为空表示自上市起即生效。
    effective_from: date | None = None
    #: 该切片生效截止日（含当天），为空表示持续有效至今。
    effective_to: date | None = None
    #: 触发本切片的客观变更原因枚举，缺失时为空。
    change_reason: ListingChangeReason | None = None

    def is_visible_on(self, as_of: date) -> bool:
        """判断该历史切片在 `as_of` 时间锁下是否已经公开生效。

        :param as_of: 时间锁截止日（含当天）。
        :returns: 若生效起点不晚于 `as_of`（或未限定起点）则返回 True。
        """
        return self.effective_from is None or self.effective_from <= as_of

    def is_active_on(self, as_of: date) -> bool:
        """判断该历史切片在 `as_of` 当日是否正处于生效期。

        :param as_of: 查询日期（含当天）。
        :returns: 若满足 `effective_from <= as_of <= effective_to`（空端不限）则返回 True。
        """
        start_ok = self.effective_from is None or self.effective_from <= as_of
        end_ok = self.effective_to is None or as_of <= self.effective_to
        return start_ok and end_ok


@dataclass(frozen=True)
class SecurityEntity:
    """单家公司在特定交易所与制度板块挂牌的上市证券领域实体，实现 `SecurityIndex`。"""

    #: 交易所与保留前导零证券代码的唯一坐标（唯一标识由 `coord.get_security_id()` 实时给出）。
    coord: SecurityCoord
    #: 交易所官方披露的发行人法定全称（如“中国长江电力股份有限公司”）。
    issuer_name: str
    #: 该上市市场的交易、派息与财报计价币种枚举。
    currency: Currency
    #: A 股巨潮资讯网官方内部机构编号，非 A 股或未登记时为空。
    cninfo_org_id: str | None = None
    #: 港交所披露易官方内部证券编号，非港股或未登记时为空。
    hkex_stock_id: str | None = None
    #: 当前所属交易板块枚举（参考 ISO 10383 Segment MIC），未标注时为空。
    market_segment: MarketSegment | None = None
    #: 按时间升序排列的 CRSP 风格挂牌历史切片（同板块换号/更名）；为空表示未发生或未登记历史变更。
    listing_history: tuple[ListingHistoryEntry, ...] = ()
    #: 跨板块转板或合并承接的前驱证券标识（物理目录分离、不跨制度拼接股价），无前驱时为空。
    predecessor_security_id: str | None = None
    #: 跨板块转板或合并承接的后继证券标识（物理目录分离、不跨制度拼接股价），无后继时为空。
    successor_security_id: str | None = None

    def get_security_coord(self) -> SecurityCoord:
        """读取上市证券全局唯一物理坐标。

        :returns: 证券坐标值对象。
        """
        return self.coord

    def matches_coord(self, target: SecurityCoord) -> bool:
        """判断目标证券坐标是否命中本证券的主坐标或同板块历史改号坐标。

        :param target: 待匹配的证券坐标。
        :returns: 命中主坐标或任意历史切片坐标时返回 True。
        """
        if self.coord == target:
            return True
        return any(entry.coord == target for entry in self.listing_history)

    def visible_history_on(self, as_of: date) -> tuple[ListingHistoryEntry, ...]:
        """在 `as_of` 时间锁下返回已生效的挂牌历史切片（自动遮蔽未来终止日以防剧透）。

        :param as_of: 时间锁截止日（含当天）。
        :returns: 仅包含 `effective_from <= as_of` 且未来 `effective_to` 置空的切片元组。
        """
        sliced: list[ListingHistoryEntry] = []
        for entry in self.listing_history:
            if not entry.is_visible_on(as_of):
                continue
            masked_end = (
                None
                if entry.effective_to is not None and entry.effective_to > as_of
                else entry.effective_to
            )
            if masked_end == entry.effective_to:
                sliced.append(entry)
            else:
                sliced.append(
                    ListingHistoryEntry(
                        coord=entry.coord,
                        short_name=entry.short_name,
                        segment=entry.segment,
                        effective_from=entry.effective_from,
                        effective_to=None,
                        change_reason=entry.change_reason,
                    ),
                )
        return tuple(sliced)

    def active_entry_on(self, as_of: date) -> ListingHistoryEntry | None:
        """定位 `as_of` 当日生效的挂牌历史切片（无精确命中时回退至不晚于 `as_of` 的最新切片）。

        :param as_of: 时间锁截止日（含当天）。
        :returns: 生效中的历史切片；未配置 `listing_history` 或尚无可见切片时返回 None。
        """
        visible = self.visible_history_on(as_of)
        for entry in visible:
            if entry.is_active_on(as_of):
                return entry
        return visible[-1] if visible else None


@dataclass(frozen=True)
class CompanyEntity:
    """场景知识库中单家公司的聚合根实体，实现 `ResolvedCompanyIndex`。"""

    #: 场景知识库全局唯一的正整数公司 ID。
    company_id: int
    #: 落盘即冻结的本地物理目录名（格式 `<4位零填充编号>_<slug>`，如 `0003_wan_ke_a`）。
    dir_name: str
    #: 标准中文简称（如“万科A”）。
    canonical_name: str
    #: 常见别名、繁体名与英文名元组（如 `("万科企业", "萬科企業")`）。
    aliases: tuple[str, ...]
    #: 旗下按证券坐标去重登记的全部上市证券实体元组。
    securities: tuple[SecurityEntity, ...]

    def get_company_index(self) -> int:
        """读取公司全局唯一整数标识。

        :returns: 正整数公司 ID。
        """
        return self.company_id

    def get_company_dir_name(self) -> str:
        """读取公司已冻结的本地物理目录名。

        :returns: 物理目录名。
        """
        return self.dir_name

    def get_security(self, security: SecurityIndex) -> SecurityEntity | None:
        """按证券坐标定位该公司旗下的指定上市证券实体（支持主坐标与历史改号坐标透明匹配）。

        :param security: 目标上市证券身份索引。
        :returns: 匹配的上市证券实体；该公司未挂牌该证券时返回 None。
        """
        target = security.get_security_coord()
        for item in self.securities:
            if item.coord == target:
                return item
        for item in self.securities:
            if item.matches_coord(target):
                return item
        return None
