"""基于本地工作区 `dataset/<slug>/scenario_background/` 与 `data/scenario/` 的只读背景仓储实现。"""

from __future__ import annotations

from datetime import date, datetime
import hashlib
import logging
from pathlib import Path
from typing import Any

from agent.common.index import ResolvedAvatarIndex
from agent.common.time_lock import is_announcement_visible, parse_as_of_cutoff
from agent.dataset.entity.background_entity import (
    BackgroundAllowedDocEntity,
    BackgroundAnnouncementMetaEntity,
    BackgroundCompanyEntryEntity,
    BackgroundDocType,
    BackgroundListingHistoryEntity,
    BackgroundManifestEntity,
    BackgroundReportMetaEntity,
    CompanyBackgroundEntity,
    MarketBackgroundEntity,
    MarketDataRefEntity,
    PdfInfoEntity,
    PdfPageContentEntity,
    PdfPagesEntity,
    PdfSearchHitEntity,
    PdfSearchResultEntity,
    PdfTocEntryEntity,
)
from core.file import contained_path, read_json

logger = logging.getLogger(__name__)

#: 单次 `read_pdf_pages` 最多允许读取的 PDF 页数硬上限。
MAX_BACKGROUND_PDF_PAGES_PER_READ = 10
#: 单次 `read_pdf_pages` 最多返回的文本字符硬上限。
MAX_BACKGROUND_PDF_CHARS_PER_READ = 32_000


def _parse_optional_date(raw: Any) -> date | None:
    """将可选 ISO 日期字符串解析为 `date`，空值返回 None。"""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    return date.fromisoformat(text[:10])


class LocalScenarioBackgroundRepository:
    """只读加载 `schema_version=2` 客观背景快照，并对关联 PDF 施加白名单、时间锁与 SHA-256 三道物理铁闸。"""

    def __init__(self, workspace_root: Path) -> None:
        """绑定本地工作区根目录，解析受控的 `dataset/` 与 `data/scenario/` 物理边界。

        :param workspace_root: 包含 `dataset/` 与 `data/scenario/` 的本地工作区根目录。
        """
        #: 已解析的工作区根目录。
        self._workspace_root = workspace_root.resolve()
        #: 冻结数据集与伴生背景根目录。
        self._dataset_root = (self._workspace_root / "dataset").resolve()
        #: 客观场景原始文件受控根目录（PDF 白名单文件必须严格落在此目录内）。
        self._scenario_root = (self._workspace_root / "data" / "scenario").resolve()

    def _video_bg_dir(self, avatar: ResolvedAvatarIndex, bvid: str, cid: str) -> Path:
        """定位并校验单期视频的 `scenario_background/<bvid>/<cid>` 目录边界。"""
        return contained_path(
            self._dataset_root,
            avatar.get_avatar_slug(),
            "scenario_background",
            bvid,
            cid,
        )

    def has_background(
        self, avatar: ResolvedAvatarIndex, bvid: str, cid: str,
    ) -> bool:
        """轻量检查指定 `(bvid, cid)` 是否已存在 `manifest.json`。

        :param avatar: 已核验数字人身份索引。
        :param bvid: 视频投稿标识。
        :param cid: 分 P 标识。
        :returns: 存在返回 True，否则返回 False。
        """
        try:
            manifest_path = contained_path(
                self._video_bg_dir(avatar, bvid, cid), "manifest.json",
            )
        except ValueError:
            return False
        return manifest_path.is_file()

    def get_manifest(
        self, avatar: ResolvedAvatarIndex, bvid: str, cid: str,
    ) -> BackgroundManifestEntity | None:
        """加载并严格校验单期视频的背景总表（`manifest.json`）。

        :param avatar: 已核验数字人身份索引。
        :param bvid: 视频投稿标识。
        :param cid: 分 P 标识。
        :returns: 背景总表实体；不存在时返回 None。
        :raises OSError: 总表格式错误、锚点不符或存在未来时间锁违规。
        """
        try:
            video_dir = self._video_bg_dir(avatar, bvid, cid)
            manifest_path = contained_path(video_dir, "manifest.json")
        except ValueError as exc:
            raise OSError(f"客观背景目录路径非法：{exc}") from exc

        if not manifest_path.is_file():
            return None

        try:
            raw = read_json(manifest_path)
            if raw.get("schema_version") != 2:
                raise ValueError(f"不支持的背景快照 schema_version：{raw.get('schema_version')}")
            if str(raw.get("bvid")) != bvid or str(raw.get("cid")) != cid:
                raise ValueError("背景总表内 (bvid, cid) 与目录锚点不一致")

            as_of = date.fromisoformat(str(raw["as_of"])[:10])
            published_at = datetime.fromisoformat(str(raw["published_at"]))
            generated_at = datetime.fromisoformat(str(raw["generated_at"]))

            companies = tuple(
                BackgroundCompanyEntryEntity(
                    company_id=int(item["company_id"]),
                    dir_name=str(item["dir_name"]),
                    canonical_name=str(item["canonical_name"]),
                    aliases=tuple(str(a) for a in item.get("aliases", [])),
                    active_markets=tuple(str(m) for m in item.get("active_markets", [])),
                    file=str(item["file"]),
                )
                for item in raw.get("companies", [])
            )

            allowed_docs: dict[str, BackgroundAllowedDocEntity] = {}
            raw_allowed = raw.get("allowed_reference_files", {})
            if not isinstance(raw_allowed, dict):
                raise ValueError("allowed_reference_files 必须为以 doc_id 为键的字典")
            for doc_id, entry in raw_allowed.items():
                pub_date = date.fromisoformat(str(entry["published_at"])[:10])
                if pub_date > as_of:
                    raise ValueError(
                        f"背景白名单时间锁违规：doc_id={doc_id} 的披露日 {pub_date} 晚于 as_of={as_of}",
                    )
                allowed_docs[str(doc_id)] = BackgroundAllowedDocEntity(
                    doc_id=str(doc_id),
                    company_id=int(entry["company_id"]),
                    security_id=str(entry["security_id"]),
                    doc_type=BackgroundDocType(str(entry["doc_type"])),
                    published_at=pub_date,
                    local_pdf_path=str(entry["local_pdf_path"]),
                    pdf_sha256=str(entry["pdf_sha256"]),
                )

            return BackgroundManifestEntity(
                bvid=bvid,
                cid=cid,
                video_title=str(raw.get("video_title", "")),
                published_at=published_at,
                as_of=as_of,
                generated_at=generated_at,
                companies=companies,
                allowed_docs=allowed_docs,
                unregistered_companies=tuple(
                    str(u) for u in (raw.get("unregistered_companies") or [])
                ),
            )
        except (KeyError, TypeError, ValueError, OSError) as exc:
            logger.error("加载客观背景总表失败 bvid=%s cid=%s err=%s", bvid, cid, exc)
            raise OSError(f"客观背景总表无效：{exc}") from exc

    def get_company_background(
        self,
        avatar: ResolvedAvatarIndex,
        manifest: BackgroundManifestEntity,
        company_file: str,
    ) -> CompanyBackgroundEntity:
        """读取单家公司背景索引子文件并校验锚点及白名单一致性。

        :param avatar: 已核验数字人身份索引。
        :param manifest: 所属视频总表实体。
        :param company_file: 相对视频背景目录的子文件路径。
        :returns: 单家公司背景索引实体。
        :raises OSError: 文件缺失、损坏、锚点不符或含非法 `doc_id`。
        """
        try:
            video_dir = self._video_bg_dir(avatar, manifest.bvid, manifest.cid)
            file_path = contained_path(video_dir, *Path(company_file).parts)
        except ValueError as exc:
            raise OSError(f"公司背景文件路径非法：{company_file}") from exc
        if not file_path.is_file():
            raise OSError(f"公司背景文件缺失：{company_file}")

        try:
            raw = read_json(file_path)
            if raw.get("schema_version") != 2:
                raise ValueError(f"不支持的公司背景 schema_version：{raw.get('schema_version')}")
            if str(raw.get("bvid")) != manifest.bvid or str(raw.get("cid")) != manifest.cid:
                raise ValueError("公司背景文件内 (bvid, cid) 与总表不一致")
            file_as_of = date.fromisoformat(str(raw["as_of"])[:10])
            if file_as_of != manifest.as_of:
                raise ValueError(f"公司背景 as_of={file_as_of} 与总表 {manifest.as_of} 不一致")

            markets: list[MarketBackgroundEntity] = []
            for mkt in raw.get("markets", []):
                ref_raw = mkt.get("market_data_ref") or {}
                data_ref = MarketDataRefEntity(
                    earliest_trade_date=_parse_optional_date(ref_raw.get("earliest_trade_date")),
                    latest_trade_date=_parse_optional_date(ref_raw.get("latest_trade_date")),
                    bars_count_up_to_as_of=int(ref_raw.get("bars_count_up_to_as_of", 0)),
                    corporate_actions_count_up_to_as_of=int(
                        ref_raw.get("corporate_actions_count_up_to_as_of", 0),
                    ),
                )

                reports: list[BackgroundReportMetaEntity] = []
                for rep in mkt.get("financial_reports", []):
                    did = str(rep["doc_id"]) if rep.get("doc_id") else None
                    if did is not None and did not in manifest.allowed_docs:
                        raise ValueError(f"财报引用了未在总表白名单登记的 doc_id：{did}")
                    pub_d = date.fromisoformat(str(rep["published_at"])[:10])
                    if pub_d > manifest.as_of:
                        raise ValueError(f"财报披露日 {pub_d} 晚于时间锁 {manifest.as_of}")
                    reports.append(
                        BackgroundReportMetaEntity(
                            doc_id=did,
                            published_at=pub_d,
                            period_end=date.fromisoformat(str(rep["period_end"])[:10]),
                            report_type=str(rep["report_type"]),
                            title=str(rep["title"]),
                            source=str(rep.get("source", "")),
                            source_url=str(rep["source_url"]) if rep.get("source_url") else None,
                        ),
                    )

                anns: list[BackgroundAnnouncementMetaEntity] = []
                cutoff_cst = parse_as_of_cutoff(manifest.published_at)
                for ann in mkt.get("announcements", []):
                    did = str(ann["doc_id"]) if ann.get("doc_id") else None
                    if did is not None and did not in manifest.allowed_docs:
                        raise ValueError(f"公告引用了未在总表白名单登记的 doc_id：{did}")
                    pub_d = date.fromisoformat(str(ann["published_at"])[:10])
                    if pub_d > manifest.as_of:
                        raise ValueError(f"公告披露日 {pub_d} 晚于时间锁 {manifest.as_of}")
                    pub_dt_str = (
                        str(ann["published_datetime"])
                        if ann.get("published_datetime")
                        else None
                    )
                    # 运行时精确过滤当日盘后晚于视频发布时刻的公告，兜底消除静态快照同日泄露
                    if not is_announcement_visible(pub_d, pub_dt_str, cutoff_cst):
                        continue
                    anns.append(
                        BackgroundAnnouncementMetaEntity(
                            doc_id=did,
                            announcement_id=str(ann["announcement_id"]),
                            published_at=pub_d,
                            published_datetime=pub_dt_str,
                            category=str(ann.get("category", "other")),
                            title=str(ann["title"]),
                            source=str(ann.get("source", "")),
                        ),
                    )

                lh_items = tuple(
                    BackgroundListingHistoryEntity(
                        security_id=str(lh["security_id"]),
                        exchange=str(lh["exchange"]),
                        code=str(lh["code"]),
                        short_name=str(lh["short_name"]),
                        segment=str(lh["segment"]) if lh.get("segment") else None,
                        effective_from=_parse_optional_date(lh.get("effective_from")),
                        effective_to=_parse_optional_date(lh.get("effective_to")),
                        change_reason=(
                            str(lh["change_reason"]) if lh.get("change_reason") else None
                        ),
                    )
                    for lh in (mkt.get("listing_history") or [])
                )

                markets.append(
                    MarketBackgroundEntity(
                        security_id=str(mkt["security_id"]),
                        exchange=str(mkt["exchange"]),
                        code=str(mkt["code"]),
                        currency=str(mkt["currency"]),
                        market_data_ref=data_ref,
                        financial_reports=tuple(reports),
                        announcements=tuple(anns),
                        market_segment=(
                            str(mkt["market_segment"]) if mkt.get("market_segment") else None
                        ),
                        listing_history=lh_items,
                        predecessor_security_id=(
                            str(mkt["predecessor_security_id"])
                            if mkt.get("predecessor_security_id")
                            else None
                        ),
                        successor_security_id=(
                            str(mkt["successor_security_id"])
                            if mkt.get("successor_security_id")
                            else None
                        ),
                    ),
                )

            return CompanyBackgroundEntity(
                bvid=manifest.bvid,
                cid=manifest.cid,
                as_of=manifest.as_of,
                company_id=int(raw["company_id"]),
                dir_name=str(raw["dir_name"]),
                canonical_name=str(raw["canonical_name"]),
                aliases=tuple(str(a) for a in raw.get("aliases", [])),
                markets=tuple(markets),
            )
        except (KeyError, TypeError, ValueError, OSError) as exc:
            logger.error("加载公司背景文件失败 path=%s err=%s", company_file, exc)
            raise OSError(f"公司背景文件无效：{exc}") from exc

    def _resolve_verified_pdf(
        self, manifest: BackgroundManifestEntity, doc_id: str,
    ) -> tuple[Any, Path]:
        """执行三道物理铁闸校验并用 `pymupdf` 打开本地 PDF 原件。

        :param manifest: 所属视频总表实体。
        :param doc_id: 白名单文档句柄。
        :returns: `(pymupdf.Document, 已校验绝对路径)`。
        :raises LookupError: `doc_id` 不在白名单中。
        :raises OSError: 路径越界、时间锁违规、文件缺失、SHA-256 不匹配或依赖缺失。
        """
        doc_ref = manifest.allowed_docs.get(doc_id)
        if doc_ref is None:
            raise LookupError(f"未授权的文档句柄 doc_id='{doc_id}'（不在当期客观背景白名单内）")
        if doc_ref.published_at > manifest.as_of:
            raise OSError(
                f"时间锁拦截：doc_id='{doc_id}' 披露日 {doc_ref.published_at} 晚于 as_of={manifest.as_of}",
            )

        try:
            full_path = contained_path(self._workspace_root, *Path(doc_ref.local_pdf_path).parts)
        except ValueError as exc:
            raise OSError(f"PDF 路径越界或存在软链接重定向：{doc_id}") from exc

        # 强制限定 PDF 必须严格落在受控 data/scenario/ 根目录下且为 .pdf 文件。
        if not full_path.is_relative_to(self._scenario_root) or full_path.suffix.lower() != ".pdf":
            raise OSError(f"PDF 路径不在受控场景目录内：{doc_id}")
        if not full_path.is_file():
            raise OSError(f"本地 PDF 原件缺失：{doc_id}")

        raw_bytes = full_path.read_bytes()
        actual_sha = hashlib.sha256(raw_bytes).hexdigest()
        if actual_sha != doc_ref.pdf_sha256:
            raise OSError(f"本地 PDF 原件哈希校验失败（文件可能已被篡改）：{doc_id}")

        try:
            import pymupdf
        except ImportError as exc:
            raise OSError("未安装 pymupdf 依赖，无法按需读取本地 PDF 原件") from exc

        return pymupdf.open(stream=raw_bytes, filetype="pdf"), full_path

    def get_pdf_info(
        self, manifest: BackgroundManifestEntity, doc_id: str,
    ) -> PdfInfoEntity:
        """读取受控 PDF 总页数、书签目录大纲及无目录时的封面摘要。

        :param manifest: 所属视频总表实体。
        :param doc_id: 白名单文档句柄。
        :returns: PDF 元信息与目录实体。
        """
        doc, _ = self._resolve_verified_pdf(manifest, doc_id)
        try:
            toc = tuple(
                PdfTocEntryEntity(
                    level=int(level),
                    title=str(title).strip(),
                    page=int(page),
                )
                for level, title, page in doc.get_toc()[:200]
            )
            cover_preview = ""
            if not toc and len(doc) > 0:
                cover_preview = doc[0].get_text("text").strip()[:400]
            return PdfInfoEntity(
                doc_id=doc_id,
                total_pages=len(doc),
                toc=toc,
                cover_preview=cover_preview,
            )
        finally:
            doc.close()

    def search_pdf(
        self,
        manifest: BackgroundManifestEntity,
        doc_id: str,
        query: str,
        *,
        max_hits: int = 15,
    ) -> PdfSearchResultEntity:
        """在受控 PDF 内按关键词检索命中页码与局部上下文摘录。

        :param manifest: 所属视频总表实体。
        :param doc_id: 白名单文档句柄。
        :param query: 检索关键词。
        :param max_hits: 最多返回命中条数（1~30）。
        :returns: PDF 检索结果实体。
        """
        cleaned_query = query.strip()
        if not cleaned_query:
            raise ValueError("检索关键词 query 不能为空")
        capped_hits = max(1, min(30, max_hits))

        doc, _ = self._resolve_verified_pdf(manifest, doc_id)
        try:
            hits: list[PdfSearchHitEntity] = []
            lower_q = cleaned_query.lower()
            for idx in range(len(doc)):
                text = doc[idx].get_text("text")
                pos = text.lower().find(lower_q)
                if pos == -1:
                    continue
                left = max(0, pos - 80)
                right = min(len(text), pos + len(cleaned_query) + 140)
                snippet = text[left:right].replace("\n", " ").strip()
                hits.append(PdfSearchHitEntity(page=idx + 1, snippet=snippet))
                if len(hits) >= capped_hits:
                    break
            return PdfSearchResultEntity(
                doc_id=doc_id,
                query=cleaned_query,
                total_pages=len(doc),
                hits=tuple(hits),
            )
        finally:
            doc.close()

    def read_pdf_pages(
        self,
        manifest: BackgroundManifestEntity,
        doc_id: str,
        *,
        start_page: int,
        end_page: int,
    ) -> PdfPagesEntity:
        """按页码区间分页读取受控 PDF 正文（单次硬上限 10 页 / 32,000 字符）。

        :param manifest: 所属视频总表实体。
        :param doc_id: 白名单文档句柄。
        :param start_page: 1 基起始页码（含）。
        :param end_page: 1 基结束页码（含）。
        :returns: 分页 PDF 正文实体。
        """
        if start_page < 1 or end_page < start_page:
            raise ValueError(f"非法页码区间：{start_page}..{end_page}")
        if end_page - start_page + 1 > MAX_BACKGROUND_PDF_PAGES_PER_READ:
            raise ValueError(
                f"单次最多读取 {MAX_BACKGROUND_PDF_PAGES_PER_READ} 页 PDF（当前请求 {start_page}..{end_page}），"
                "请先用 get_background_pdf_info 或 search_background_pdf 定位页码后再分页读取",
            )

        doc, _ = self._resolve_verified_pdf(manifest, doc_id)
        try:
            total = len(doc)
            if start_page > total:
                raise ValueError(f"起始页 {start_page} 超过文档总页数 {total}")
            actual_end = min(total, end_page)
            pages_out: list[PdfPageContentEntity] = []
            acc_chars = 0
            truncated = False
            for page_no in range(start_page, actual_end + 1):
                text = doc[page_no - 1].get_text("text").strip()
                if acc_chars + len(text) > MAX_BACKGROUND_PDF_CHARS_PER_READ:
                    remain = max(0, MAX_BACKGROUND_PDF_CHARS_PER_READ - acc_chars)
                    text = text[:remain] + "\n...[达到单次字符上限，请缩小页码范围续读]"
                    pages_out.append(PdfPageContentEntity(page=page_no, text=text))
                    truncated = True
                    break
                pages_out.append(PdfPageContentEntity(page=page_no, text=text))
                acc_chars += len(text)
            return PdfPagesEntity(
                doc_id=doc_id,
                total_pages=total,
                start_page=start_page,
                end_page=actual_end,
                truncated=truncated,
                pages=tuple(pages_out),
            )
        finally:
            doc.close()
