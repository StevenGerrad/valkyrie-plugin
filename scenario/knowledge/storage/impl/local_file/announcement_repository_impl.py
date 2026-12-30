"""基于本地文件系统的单市场交易所一手其他法定公告目录与 PDF 校验只读仓储实现。"""

from __future__ import annotations

from datetime import date
import logging
from pathlib import Path
from typing import Any

from core.file import contained_path, read_json
from scenario.common.enums import AnnouncementCategory
from scenario.common.errors import ScenarioDataIntegrityError
from scenario.common.index import ResolvedCompanyIndex, SecurityIndex
from scenario.knowledge.storage.impl.local_file.scenario_paths import (
    market_dir_path,
    parse_date_field,
    parse_datetime_field,
)
from scenario.schema.entity.announcement_entity import (
    AnnouncementCatalogEntity,
    AnnouncementEntity,
)

logger = logging.getLogger("scenario.knowledge.storage.announcement")

_MIN_PDF_BYTES = 1024
_PDF_MAGIC = b"%PDF"


class LocalAnnouncementRepository:
    """从 `markets/<EXCHANGE>.<CODE>/announcements/` 同步只读加载其他法定公告目录并校验原件 PDF。"""

    def __init__(self, scenario_root: Path) -> None:
        """绑定本地场景知识库根目录（`workspace / "data" / "scenario"`）。

        :param scenario_root: 场景知识库根目录路径。
        """
        #: 已解析的场景知识库根目录绝对路径。
        self._scenario_root = scenario_root.resolve()

    @staticmethod
    def _parse_announcement(raw: Any, *, idx: int, path: Path) -> AnnouncementEntity:
        """校验单条法定公告登记记录并构造不可变领域实体。

        :param raw: `announcements[]` 中的单条原始对象。
        :param idx: 0 基记录索引。
        :param path: 当前 `index.json` 路径。
        :returns: 校验通过的法定公告实体。
        :raises ScenarioDataIntegrityError: 字段缺失、分类枚举非法或官方直链列表为空时抛出。
        """
        if not isinstance(raw, dict):
            raise ScenarioDataIntegrityError(
                f"公告索引 {path} 第 {idx} 条记录必须为 JSON 对象",
            )

        ann_id = raw.get("announcement_id")
        if not isinstance(ann_id, str) or not ann_id.strip():
            raise ScenarioDataIntegrityError(
                f"公告索引 {path} 第 {idx} 条缺少有效 announcement_id",
            )
        published_at = parse_date_field(raw.get("published_at"), field_name="published_at")
        assert published_at is not None

        published_datetime = raw.get("published_datetime")
        if published_datetime is not None and not isinstance(published_datetime, str):
            raise ScenarioDataIntegrityError(
                f"公告索引 {path} 第 {idx} 条 published_datetime 必须为字符串或空",
            )

        raw_cat = raw.get("category")
        try:
            category = AnnouncementCategory(raw_cat)
        except ValueError as exc:
            raise ScenarioDataIntegrityError(
                f"公告索引 {path} 第 {idx} 条 category 非法：{raw_cat!r}",
            ) from exc

        for key in ("title", "source"):
            val = raw.get(key)
            if not isinstance(val, str) or not val.strip():
                raise ScenarioDataIntegrityError(
                    f"公告索引 {path} 第 {idx} 条缺少有效字符串字段 {key}",
                )

        raw_tags = raw.get("exchange_tags", [])
        if not isinstance(raw_tags, list) or any(not isinstance(t, str) for t in raw_tags):
            raise ScenarioDataIntegrityError(
                f"公告索引 {path} 第 {idx} 条 exchange_tags 必须为字符串列表",
            )

        raw_urls = raw.get("source_urls")
        if (
            not isinstance(raw_urls, list)
            or not raw_urls
            or any(not isinstance(u, str) or not u.strip() for u in raw_urls)
        ):
            raise ScenarioDataIntegrityError(
                f"公告索引 {path} 第 {idx} 条 source_urls 必须为非空字符串列表",
            )

        local_pdf = raw.get("local_pdf")
        if local_pdf is not None:
            if not isinstance(local_pdf, str) or not local_pdf.strip():
                raise ScenarioDataIntegrityError(
                    f"公告索引 {path} 第 {idx} 条 local_pdf 必须为非空字符串或 null",
                )
            local_pdf = local_pdf.strip()

        return AnnouncementEntity(
            announcement_id=ann_id.strip(),
            published_at=published_at,
            published_datetime=published_datetime,
            category=category,
            title=raw["title"].strip(),
            exchange_tags=tuple(raw_tags),
            source=raw["source"].strip(),
            source_urls=tuple(u.strip() for u in raw_urls),
            local_pdf=local_pdf,
        )

    def get_announcement_catalog(
        self,
        company: ResolvedCompanyIndex,
        security: SecurityIndex,
    ) -> AnnouncementCatalogEntity | None:
        """读取并核验 `announcements/index.json` 的身份锚点、`announcement_id` 唯一性与倒序约定。

        :param company: 经总表核验携带冻结目录名的公司身份索引。
        :param security: 目标上市证券身份索引。
        :returns: 法定公告目录聚合根；索引文件不存在时返回 None。
        :raises ScenarioDataIntegrityError: JSON 损坏、锚点错位、ID 重复或排序违规时抛出。
        """
        market_dir = market_dir_path(self._scenario_root, company, security)
        try:
            index_path = contained_path(market_dir, "announcements", "index.json")
        except ValueError as exc:
            raise ScenarioDataIntegrityError(f"公告索引路径非法：{exc}") from exc
        if not index_path.exists():
            return None

        try:
            payload = read_json(index_path)
        except (ValueError, OSError) as exc:
            logger.error("读取公告索引失败 path=%s err=%s", index_path, exc)
            raise ScenarioDataIntegrityError(f"无法解析公告索引 {index_path}：{exc}") from exc

        expected_company_id = company.get_company_index()
        expected_coord = security.get_security_coord()
        if not isinstance(payload, dict) or payload.get("schema_version") != 1:
            raise ScenarioDataIntegrityError(f"公告索引 {index_path} schema_version 不支持")
        if payload.get("company_id") != expected_company_id:
            raise ScenarioDataIntegrityError(
                f"公告索引 {index_path} company_id 锚点错位："
                f"文件内 {payload.get('company_id')!r} vs 期望 {expected_company_id}",
            )
        if payload.get("security_id") != expected_coord.get_security_id():
            raise ScenarioDataIntegrityError(
                f"公告索引 {index_path} security_id 锚点错位："
                f"文件内 {payload.get('security_id')!r} vs 目录 {expected_coord.get_security_id()!r}",
            )

        canonical_name = payload.get("canonical_name")
        if not isinstance(canonical_name, str) or not canonical_name.strip():
            raise ScenarioDataIntegrityError(f"公告索引 {index_path} 缺少有效 canonical_name")
        updated_at = parse_datetime_field(payload.get("updated_at"), field_name="updated_at")
        raw_items = payload.get("announcements")
        if not isinstance(raw_items, list):
            raise ScenarioDataIntegrityError(f"公告索引 {index_path} announcements 必须为列表")

        items: list[AnnouncementEntity] = []
        seen_ids: set[str] = set()
        prev_sort_key: tuple[date, str, str] | None = None
        for idx, raw_item in enumerate(raw_items):
            entity = self._parse_announcement(raw_item, idx=idx, path=index_path)
            if entity.announcement_id in seen_ids:
                raise ScenarioDataIntegrityError(
                    f"公告索引 {index_path} 存在重复 announcement_id：{entity.announcement_id}",
                )
            seen_ids.add(entity.announcement_id)
            sort_key = (
                entity.published_at,
                entity.published_datetime or "",
                entity.announcement_id,
            )
            if prev_sort_key is not None and sort_key > prev_sort_key:
                raise ScenarioDataIntegrityError(
                    f"公告索引 {index_path} 第 {idx} 条未按 (published_at, published_datetime, announcement_id) 倒序排列："
                    f"{sort_key} > {prev_sort_key}",
                )
            prev_sort_key = sort_key
            items.append(entity)

        return AnnouncementCatalogEntity(
            company_id=expected_company_id,
            coord=expected_coord,
            canonical_name=canonical_name.strip(),
            updated_at=updated_at,
            announcements=tuple(items),
        )

    def resolve_announcement_pdf_path(
        self,
        company: ResolvedCompanyIndex,
        security: SecurityIndex,
        local_pdf: str,
    ) -> Path:
        """经受控路径校验解析公告原件 PDF 绝对路径，并核验文件体积与 `%PDF` 文件头。

        :param company: 经总表核验携带冻结目录名的公司身份索引。
        :param security: 目标上市证券身份索引。
        :param local_pdf: 相对当前 `announcements/` 目录的非空本地 PDF 相对路径。
        :returns: 校验通过的本地 PDF 文件绝对路径。
        :raises ScenarioDataIntegrityError: 路径越界、文件缺失、体积不足 1 KB 或缺少 `%PDF` 头时抛出。
        """
        if not isinstance(local_pdf, str) or not local_pdf.strip():
            raise ScenarioDataIntegrityError("local_pdf 必须为非空相对路径字符串")
        if "\\" in local_pdf or local_pdf.startswith("/"):
            raise ScenarioDataIntegrityError(f"local_pdf 必须使用相对正斜杠路径：{local_pdf!r}")
        parts = [seg for seg in local_pdf.split("/") if seg]
        if not parts or any(seg in (".", "..") for seg in parts):
            raise ScenarioDataIntegrityError(f"local_pdf 包含非法路径片段：{local_pdf!r}")

        market_dir = market_dir_path(self._scenario_root, company, security)
        try:
            ann_dir = contained_path(market_dir, "announcements")
            pdf_path = contained_path(ann_dir, *parts)
        except ValueError as exc:
            raise ScenarioDataIntegrityError(f"公告 PDF 路径越界：{exc}") from exc

        if not pdf_path.is_file():
            raise ScenarioDataIntegrityError(f"公告原件 PDF 文件不存在：{pdf_path}")
        try:
            size = pdf_path.stat().st_size
            if size < _MIN_PDF_BYTES:
                raise ScenarioDataIntegrityError(
                    f"公告原件 PDF 体积异常（仅 {size} 字节，低于 {_MIN_PDF_BYTES} 字节）：{pdf_path}",
                )
            with pdf_path.open("rb") as stream:
                header = stream.read(len(_PDF_MAGIC))
        except OSError as exc:
            if isinstance(exc, ScenarioDataIntegrityError):
                raise
            raise ScenarioDataIntegrityError(f"读取公告 PDF 失败 {pdf_path}：{exc}") from exc

        if header != _PDF_MAGIC:
            raise ScenarioDataIntegrityError(
                f"公告原件缺少合法 %PDF 文件头（实际 {header!r}）：{pdf_path}",
            )
        return pdf_path
