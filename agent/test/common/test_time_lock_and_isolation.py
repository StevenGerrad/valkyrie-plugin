"""验证物理时间锁、冻结数据集时间单调性校验、v0.1.x 时间桶无泄露分片及真盘多期历史/盘后隔离。"""

from __future__ import annotations

from datetime import date, datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest

from agent.common.index import QuestionCoord
from agent.common.time_lock import (
    effective_market_as_of_date,
    format_cst_iso,
    is_announcement_visible,
    parse_as_of_cutoff,
)
from agent.dataset.storage.impl.local_file.frozen_dataset_repository_impl import (
    LocalFrozenDatasetRepository,
)
from agent.dataset.storage.impl.local_file.scenario_background_repository_impl import (
    LocalScenarioBackgroundRepository,
)
from agent.dataset.service.background_read.impl.background_read_service_impl import (
    BackgroundReadServiceImpl,
    make_announcement_doc_id,
    make_report_doc_id,
)
from agent.test.fixture_builder import build_synthetic_workspace
from agent.training.entity.experiment_entity import (
    ShardTokenEntity,
    StepStateEntity,
    TokenStatus,
    TrackAStatus,
    TrackBStatus,
    WorkerRole,
)
from agent.training.service.state_machine.v0_1_x.impl.sandbox_policy import (
    chunk_coords_by_time_bucket,
    resolve_token_max_as_of,
)
from scenario.knowledge.service.scenario_read.impl.scenario_read_service_impl import (
    ScenarioReadServiceImpl,
)
from scenario.knowledge.storage.impl.local_file.announcement_repository_impl import (
    LocalAnnouncementRepository,
)
from scenario.knowledge.storage.impl.local_file.company_repository_impl import (
    LocalCompanyRepository,
)
from scenario.knowledge.storage.impl.local_file.financial_report_repository_impl import (
    LocalFinancialReportRepository,
)
from scenario.knowledge.storage.impl.local_file.market_data_repository_impl import (
    LocalMarketDataRepository,
)


class _StubAvatar:
    def get_avatar_index(self) -> int:
        return 1

    def get_avatar_slug(self) -> str:
        return "test_blogger"


class _StubDataset:
    def __init__(self, ds_id: str) -> None:
        self._id = ds_id

    def get_dataset_index(self) -> str:
        return self._id


class TimeLockAndEndogenousIsolationTests(unittest.IsolatedAsyncioTestCase):
    """覆盖 P0 单调性校验、时间桶分片零混装与真实 `data/scenario/` 时间因果隔离。"""

    def test_time_lock_intraday_and_same_day_announcement_precision(self) -> None:
        # 北京时间 10:46（UTC 02:46）盘中视频 -> 日线必须回退 T-1
        intraday = parse_as_of_cutoff("2021-07-09T02:46:05+00:00")
        self.assertEqual(format_cst_iso(intraday), "2021-07-09T10:46:05+08:00")
        self.assertEqual(effective_market_as_of_date(intraday), date(2021, 7, 8))

        # 北京时间 16:01（UTC 08:01）盘后视频 -> 日线可用当日收盘，但 17:35 盘后公告必须屏蔽
        post_close = parse_as_of_cutoff("2021-06-24T08:01:21+00:00")
        self.assertEqual(effective_market_as_of_date(post_close), date(2021, 6, 24))
        self.assertFalse(is_announcement_visible(date(2021, 6, 24), "2021-06-24 17:35", post_close))
        self.assertTrue(is_announcement_visible(date(2021, 6, 24), "2021-06-24 00:00", post_close))

    def test_dataset_repository_rejects_chronological_inversion(self) -> None:
        """只要冻结数据集存在任意发布时间倒挂，加载层必须直接硬报错拒绝。"""
        with tempfile.TemporaryDirectory() as directory:
            ws = build_synthetic_workspace(Path(directory))
            idx_path = ws / "dataset" / "test_blogger" / "common_dataset.json"
            raw = json.loads(idx_path.read_text(encoding="utf-8"))
            # 人为令 seq=2 的 published_at 早于 seq=1
            raw["items"][0]["published_at"] = "2021-06-10T10:00:00+00:00"
            raw["items"][1]["published_at"] = "2021-06-09T10:00:00+00:00"
            raw["steps"][0]["published_from"] = raw["items"][0]["published_at"]
            raw["steps"][0]["published_to"] = raw["items"][0]["published_at"]
            raw["steps"][1]["published_from"] = raw["items"][1]["published_at"]
            raw["steps"][1]["published_to"] = raw["items"][1]["published_at"]
            idx_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")

            repo = LocalFrozenDatasetRepository(ws / "dataset")
            with self.assertRaises(OSError):
                repo.get_dataset(_StubAvatar(), _StubDataset("common_dataset"))

    def test_time_bucket_sharding_never_mixes_different_dates(self) -> None:
        """验证即使 `actor_shard_size=10`，跨日期题目也会被硬拆入不同分片并获得各自精确 `max_as_of`。"""
        with tempfile.TemporaryDirectory() as directory:
            ws = build_synthetic_workspace(Path(directory))
            repo = LocalFrozenDatasetRepository(ws / "dataset")
            catalog = repo.get_dataset(_StubAvatar(), _StubDataset("common_dataset"))
            assert catalog is not None

            mixed_coords = (
                QuestionCoord(seq=1, sample_index=1),
                QuestionCoord(seq=2, sample_index=1),
                QuestionCoord(seq=1, sample_index=2),
            )
            chunks = chunk_coords_by_time_bucket(mixed_coords, catalog, chunk_size=10)
            self.assertEqual(len(chunks), 2)
            self.assertEqual(chunks[0], (QuestionCoord(seq=1, sample_index=1), QuestionCoord(seq=1, sample_index=2)))
            self.assertEqual(chunks[1], (QuestionCoord(seq=2, sample_index=1),))

            now = datetime.now(timezone.utc)
            st = StepStateEntity(
                step=2,
                parent_generation_id="v0001",
                candidate_generation_id="v0002",
                track_a_status=TrackAStatus.FORWARD_TESTING,
                track_b_status=TrackBStatus.TRAINING,
                tokens={},
                created_at=now,
            )
            tok_seq1 = ShardTokenEntity(
                token="t1", role=WorkerRole.B2_REGRESSION_ACTOR, shard_id="s1",
                attempt=1, status=TokenStatus.ISSUED, keys=chunks[0],
                target_generation_id="v0002", issued_at=now,
            )
            tok_seq2 = ShardTokenEntity(
                token="t2", role=WorkerRole.B2_REGRESSION_ACTOR, shard_id="s2",
                attempt=1, status=TokenStatus.ISSUED, keys=chunks[1],
                target_generation_id="v0002", issued_at=now,
            )
            tok_judge = ShardTokenEntity(
                token="tj", role=WorkerRole.B3_REGRESSION_JUDGE, shard_id="sj",
                attempt=1, status=TokenStatus.ISSUED, keys=chunks[0],
                target_generation_id="v0002", issued_at=now,
            )
            as_of_1 = resolve_token_max_as_of(catalog, st, tok_seq1)
            as_of_2 = resolve_token_max_as_of(catalog, st, tok_seq2)
            self.assertIsNotNone(as_of_1)
            self.assertIsNotNone(as_of_2)
            self.assertNotEqual(as_of_1, as_of_2)
            self.assertIsNone(resolve_token_max_as_of(catalog, st, tok_judge))

    async def test_real_workspace_historical_depth_and_evening_leak_block(self) -> None:
        """在真实工作区 `data/scenario/` 上验证：同公司跨年历史 PDF 自由可查，同日盘后公告精确拦截。"""
        ws = Path("f:/research/project/valkyrie-plugin")
        scenario_root = ws / "data" / "scenario"
        if not (scenario_root / "companies").exists():
            self.skipTest("本地缺少真实 data/scenario 数据")

        scenario_svc = ScenarioReadServiceImpl(
            LocalCompanyRepository(scenario_root),
            LocalMarketDataRepository(scenario_root),
            LocalFinancialReportRepository(scenario_root),
            LocalAnnouncementRepository(scenario_root),
            workspace_root=ws,
        )
        bg_svc = BackgroundReadServiceImpl(
            LocalScenarioBackgroundRepository(ws),
            scenario_svc,
            workspace_root=ws,
        )

        # 1. 同公司（银亿股份）在 2021-07-01 自由回查 2021-01 重整进展公告与 2019/2020 多期年报
        yy_bg = await bg_svc.get_company_background(
            "银亿股份",
            "2021-07-01T22:17:35+08:00",
            announcement_start_date=date(2021, 1, 1),
            announcement_keyword="重整计划",
        )
        rep_years = {r.period_end.year for r in yy_bg.markets[0].financial_reports}
        self.assertTrue({2019, 2020, 2021}.issubset(rep_years))
        ann_dates = [a.published_at for a in yy_bg.markets[0].announcements]
        self.assertIn(date(2021, 1, 15), ann_dates)

        # 2. 真实 2021-06-24 16:01 CST 视频：紫金矿业当日 17:35 盘后公告必须被过滤且 doc_id 被硬拦截！
        zj_bg = await bg_svc.get_company_background("紫金矿业", "2021-06-24T16:01:21+08:00")
        for mk in zj_bg.markets:
            for ann in mk.announcements:
                if ann.published_at == date(2021, 6, 24) and ann.published_datetime:
                    self.assertLessEqual(ann.published_datetime, "2021-06-24 16:01")

        # 3. 未来 2021-08-30 银亿半年报在 2021-07-01 下硬拦截
        future_yy_rep = make_report_doc_id("SZSE.000981", date(2021, 8, 30), date(2021, 6, 30), "HY")
        with self.assertRaises(LookupError):
            await bg_svc.get_pdf_info(future_yy_rep, "2021-07-01T22:17:35+08:00")

        # 4. 真实 2021-06-25 银亿深交所问询函在 2021-06-23 下硬拦截，在 2021-07-01 下放行
        inquiry_doc = make_announcement_doc_id("SZSE.000981", date(2021, 6, 25), "1210328735")
        with self.assertRaises(LookupError):
            await bg_svc.get_pdf_info(inquiry_doc, "2021-06-23T16:00:00+08:00")
        ok_info = await bg_svc.get_pdf_info(inquiry_doc, "2021-07-01T22:17:35+08:00")
        self.assertGreater(ok_info.total_pages, 50)

        # 5. 未来更名遮蔽：银亿股份在 2021-07-01 绝不泄露 2023 更名“山子高科”
        self.assertNotIn("山子高科", yy_bg.aliases)
        self.assertEqual(yy_bg.markets[0].market_segment, "SZSE_MAIN")
        self.assertEqual(len(yy_bg.markets[0].listing_history), 1)
        self.assertIsNone(yy_bg.markets[0].listing_history[0].effective_to)

        # 6. 拟上市空市场壳（惠丰钻石 2022-07 才上市北交所）：2021-12-15 下不报错且不泄露未来代码
        hf_search = await bg_svc.resolve_companies("惠丰钻石", "2021-12-15T16:00:00+08:00")
        self.assertEqual(len(hf_search.companies), 1)
        self.assertEqual(hf_search.companies[0].active_markets, [])
        hf_bg = await bg_svc.get_company_background("惠丰钻石", "2021-12-15T16:00:00+08:00")
        self.assertEqual(hf_bg.canonical_name, "惠丰钻石")
        self.assertEqual(hf_bg.markets, [])

        # 7. 未来 H 股 IPO 遮蔽：中国中免在 2021-06-30 仅见 SSE.601888，不泄露 2022-08 才上市的 HKEX.01880
        cdf_bg = await bg_svc.get_company_background("中国中免", "2021-06-30T16:00:00+08:00")
        self.assertEqual([m.security_id for m in cdf_bg.markets], ["SSE.601888"])

        # 8. 北交所历史代码透明路由：华维设计在 2021-12-15 投影为 BSE.833427（非 2025 换号后的 BSE.920427）且直取日线
        hw_bg = await bg_svc.get_company_background("华维设计", "2021-12-15T16:00:00+08:00")
        self.assertEqual([m.security_id for m in hw_bg.markets], ["BSE.833427"])
        self.assertEqual(hw_bg.markets[0].market_segment, "BSE_MAIN")
        self.assertIsNotNone(hw_bg.markets[0].price_summary)

        # 9. 全量 175 期 scenario_background v2 快照兼容性校验（含惠丰钻石空市场壳与美股 unregistered_companies）
        bg_repo = LocalScenarioBackgroundRepository(ws)
        bg_root = ws / "dataset" / "shi_shi_jiu_cai" / "scenario_background"
        manifests = sorted(bg_root.rglob("manifest.json"))
        self.assertGreaterEqual(len(manifests), 175)

        class _RealAvatar:
            def get_avatar_index(self) -> int:
                return 1
            def get_avatar_slug(self) -> str:
                return "shi_shi_jiu_cai"

        real_av = _RealAvatar()
        empty_market_shells = 0
        unreg_hits = 0
        for mp in manifests:
            bvid = mp.parent.parent.name
            cid = mp.parent.name
            man = bg_repo.get_manifest(real_av, bvid, cid)
            assert man is not None
            if man.unregistered_companies:
                unreg_hits += 1
            for comp_entry in man.companies:
                cbg = bg_repo.get_company_background(real_av, man, comp_entry.file)
                if not cbg.markets:
                    empty_market_shells += 1
        self.assertGreaterEqual(empty_market_shells, 4)
        self.assertGreater(unreg_hits, 0)


if __name__ == "__main__":
    unittest.main()
