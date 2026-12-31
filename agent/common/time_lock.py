"""提供全模块统一的物理时间戳解析、盘中 T-1 行情截断与公告/财报精确因果时间锁工具。"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

#: 东八区北京时间固定时区偏移（A 股/港股与中文视频发布统一以此为交易日基准）。
CST = timezone(timedelta(hours=8))

#: A 股常规收盘时刻（北京时间 15:00）。
A_SHARE_CLOSE_HOUR_CST = 15


def parse_as_of_cutoff(raw: str | date | datetime) -> datetime:
    """将日期、时间戳或 ISO 字符串规范解析为带东八区时区的精确截止时刻 `datetime`。

    - 传入 `datetime`：带时区时转为 CST；无时区时默认按 CST 解释；
    - 传入 `date` 或纯日期字符串（`YYYY-MM-DD`）：视为该北京自然日收盘后末刻 `23:59:59+08:00`；
    - 传入完整 ISO 时间戳字符串（含 `Z` 或偏移量）：精确转换至 CST，保留秒级精度。

    :param raw: 待解析的日期、时间戳或 ISO 字符串。
    :returns: 带 `CST (+08:00)` 时区的精确截止时刻。
    :raises ValueError: 无法解析为合法日期或 ISO 时间戳。
    """
    if isinstance(raw, datetime):
        if raw.tzinfo is None:
            return raw.replace(tzinfo=CST)
        return raw.astimezone(CST)
    if isinstance(raw, date):
        return datetime.combine(raw, time(23, 59, 59), tzinfo=CST)

    cleaned = str(raw).strip()
    if not cleaned:
        raise ValueError("as_of 时间锁不能为空")

    # 兼容 `YYYY-MM-DD HH:MM` / `YYYY-MM-DDTHH:MM:SSZ` 与纯 `YYYY-MM-DD`
    if len(cleaned) == 10 and cleaned[4] == "-" and cleaned[7] == "-":
        d = date.fromisoformat(cleaned)
        return datetime.combine(d, time(23, 59, 59), tzinfo=CST)

    norm = cleaned[:-1] + "+00:00" if cleaned.endswith("Z") else cleaned
    dt = datetime.fromisoformat(norm)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=CST)
    return dt.astimezone(CST)


def format_cst_iso(dt: datetime) -> str:
    """将 `datetime` 规范格式化为无微秒的东八区 ISO 8601 字符串（如 `2021-07-01T16:08:44+08:00`）。

    :param dt: 待格式化时间戳。
    :returns: 东八区 ISO 8601 字符串。
    """
    cst_dt = parse_as_of_cutoff(dt).replace(microsecond=0)
    return cst_dt.isoformat()


def effective_market_as_of_date(cutoff_cst: datetime) -> date:
    """依据观测截止时刻计算无盘中泄露风险的日线行情截止交易日。

    若观测时刻早于北京时间 15:00（A 股尚未收盘），日线收盘价与全天高低/成交量均属未来信息，
    强制回退至前一自然日（`T - 1`），确保 `get_market_prices` 仅返回前一个已收盘交易日及之前的数据。

    :param cutoff_cst: 已规范化为东八区的截止时刻。
    :returns: 合法的日线行情最大截止日期。
    """
    cst_dt = parse_as_of_cutoff(cutoff_cst)
    if cst_dt.hour < A_SHARE_CLOSE_HOUR_CST:
        return cst_dt.date() - timedelta(days=1)
    return cst_dt.date()


def parse_optional_cst_datetime(raw: str | None) -> datetime | None:
    """尝试将公告/文档的精确披露时间字符串解析为东八区 `datetime`。

    :param raw: 如 `"2021-06-24 17:35"` 或 ISO 字符串；空值返回 None。
    :returns: 解析成功的东八区 `datetime`；空值或非法格式返回 None。
    """
    if not raw:
        return None
    cleaned = str(raw).strip()
    if not cleaned or len(cleaned) <= 10:
        return None
    try:
        norm = cleaned[:-1] + "+00:00" if cleaned.endswith("Z") else cleaned
        dt = datetime.fromisoformat(norm)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=CST)
        return dt.astimezone(CST)
    except ValueError:
        return None


def is_announcement_visible(
    published_at: date,
    published_datetime: str | None,
    cutoff_cst: datetime,
) -> bool:
    """判断单条公告在精确观测截止时刻 `cutoff_cst` 下是否已公开披露（严防同日盘后公告泄露）。

    :param published_at: 公告披露日期。
    :param published_datetime: 公告精确披露时间字符串（可为空）。
    :param cutoff_cst: 东八区观测截止时刻。
    :returns: 已公开可见返回 True，否则返回 False。
    """
    cst_cutoff = parse_as_of_cutoff(cutoff_cst)
    if published_at > cst_cutoff.date():
        return False
    exact_dt = parse_optional_cst_datetime(published_datetime)
    if exact_dt is not None and exact_dt > cst_cutoff:
        return False
    return True


def is_report_visible(
    published_at: date,
    cutoff_cst: datetime,
    published_datetime: str | None = None,
) -> bool:
    """判断单份财报在精确观测截止时刻 `cutoff_cst` 下是否已公开披露（兼容精确到分钟的披露时间）。

    :param published_at: 财报法定披露日期。
    :param cutoff_cst: 东八区观测截止时刻。
    :param published_datetime: 可选精确到分钟的披露时间字符串。
    :returns: 已公开可见返回 True，否则返回 False。
    """
    return is_announcement_visible(published_at, published_datetime, cutoff_cst)
