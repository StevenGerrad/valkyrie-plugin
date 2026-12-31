"""测试令牌门控客观背景服务（`TrainingBackgroundServiceImpl`）与全角色防泄露隔离矩阵。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import pymupdf

from agent.common.errors import TokenPermissionError
from agent.dataset.service.background_read.dto.background_read_service_dto import (
    GetBackgroundMarketPricesParam,
)
from agent.dataset.service.background_read.impl.background_read_service_impl import (
    BackgroundReadServiceImpl,
)
from agent.dataset.storage.impl.local_file.frozen_dataset_repository_impl import (
    LocalFrozenDatasetRepository,
)
from agent.dataset.storage.impl.local_file.scenario_background_repository_impl import (
    LocalScenarioBackgroundRepository,
)
from agent.test.fixture_builder import build_synthetic_workspace
from agent.training.entity.experiment_entity import WorkerRole
from agent.training.service.background.impl.training_background_service_impl import (
    TrainingBackgroundServiceImpl,
)
from agent.training.service.state_machine.dto.training_control_service_dto import (
    InitExperimentParam,
    PrepareStepParam,
)
from agent.training.service.state_machine.dto.training_worker_service_dto import (
    CommitCandidateParam,
    GetTrainingInfoParam,
    QuestionPredictionInput,
    SubmitPredictionsParam,
)
from agent.training.service.state_machine.impl.v0_0_x import (
    TrainingControlServiceImpl,
    TrainingWorkerServiceImpl,
)
from agent.training.storage.impl.local_file.evaluation_shard_repository_impl import (
    LocalEvaluationShardRepository,
)
from agent.training.storage.impl.local_file.experiment_state_repository_impl import (
    LocalExperimentStateRepository,
)
from agent.training.storage.impl.local_file.generation_snapshot_repository_impl import (
    LocalGenerationSnapshotRepository,
)
from ingestion.service.avatar_read.impl.avatar_read_service_impl import (
    AvatarReadServiceImpl,
)
from ingestion.storage.impl.local_file.avatar_repository_impl import (
    LocalAvatarRepository,
)
from scenario.common.enums import Currency
from scenario.knowledge.service.scenario_read.dto.scenario_read_service_dto import (
    CorporateActionListDetail,
    MarketPriceSeriesDetail,
    PriceBarInfo,
)


class _AvatarId:
    def __init__(self, v: int) -> None:
        self._v = v

    def get_avatar_index(self) -> int:
        return self._v


class _DatasetId:
    def __init__(self, v: str) -> None:
        self._v = v

    def get_dataset_index(self) -> str:
        return self._v


class _ExpId:
    def __init__(self, v: str) -> None:
        self._v = v

    def get_experiment_index(self) -> str:
        return self._v


class _TokId:
    def __init__(self, v: str) -> None:
        self._v = v

    def get_dispatch_token_index(self) -> str:
        return self._v


class _FakeScenarioSvc:
    async def get_market_prices(self, security, param) -> MarketPriceSeriesDetail:
        bar = PriceBarInfo(
            trade_date=param.as_of,
            period_start_date=param.as_of,
            open=Decimal("20.0"),
            high=Decimal("21.0"),
            low=Decimal("19.5"),
            close=Decimal("20.5"),
            volume=Decimal("500000"),
            amount=Decimal("10250000"),
            adjustment_factor=Decimal("1"),
        )
        return MarketPriceSeriesDetail(
            company_id=3,
            security_id=security.get_security_coord().get_security_id(),
            canonical_name="万科A",
            currency=Currency.CNY,
            as_of=param.as_of,
            adjustment=param.adjustment,
            period=param.period,
            bars=[bar],
        )

    async def list_corporate_actions(self, security, param) -> CorporateActionListDetail:
        return CorporateActionListDetail(
            company_id=3,
            security_id=security.get_security_coord().get_security_id(),
            canonical_name="万科A",
            currency=Currency.CNY,
            as_of=param.as_of,
            events=[],
        )


def _attach_background_for_item(ws: Path, slug: str, bvid: str, cid: str, as_of: str) -> str:
    """在合成工作区中为指定视频构造一份合法的 schema_version=2 背景快照与 PDF。"""
    pdf_rel = f"data/scenario/companies/0003_wan_ke_a/markets/SZSE.000002/financial_reports/{as_of}/report.pdf"
    pdf_path = ws / pdf_rel
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), f"Report as_of={as_of} key_metric=12345")
    doc.save(str(pdf_path))
    doc.close()
    sha = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
    doc_id = f"fr:SZSE.000002:{as_of}:FY"

    bg_dir = ws / "dataset" / slug / "scenario_background" / bvid / cid
    (bg_dir / "companies").mkdir(parents=True, exist_ok=True)
    (bg_dir / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "bvid": bvid,
                "cid": cid,
                "video_title": "SECRET_TITLE_DO_NOT_LEAK",
                "published_at": f"{as_of}T09:00:00+00:00",
                "as_of": as_of,
                "generated_at": "2026-12-31T08:00:00+00:00",
                "companies": [
                    {
                        "company_id": 3,
                        "dir_name": "0003_wan_ke_a",
                        "canonical_name": "万科A",
                        "aliases": [],
                        "active_markets": ["SZSE.000002"],
                        "file": "companies/0003_wan_ke_a.json",
                    },
                ],
                "allowed_reference_files": {
                    doc_id: {
                        "company_id": 3,
                        "security_id": "SZSE.000002",
                        "doc_type": "financial_report",
                        "published_at": as_of,
                        "local_pdf_path": pdf_rel,
                        "pdf_sha256": sha,
                    },
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (bg_dir / "companies" / "0003_wan_ke_a.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "bvid": bvid,
                "cid": cid,
                "as_of": as_of,
                "company_id": 3,
                "dir_name": "0003_wan_ke_a",
                "canonical_name": "万科A",
                "aliases": [],
                "markets": [
                    {
                        "security_id": "SZSE.000002",
                        "exchange": "SZSE",
                        "code": "000002",
                        "currency": "CNY",
                        "market_data_ref": {
                            "earliest_trade_date": "2020-01-01",
                            "latest_trade_date": as_of,
                            "bars_count_up_to_as_of": 100,
                            "corporate_actions_count_up_to_as_of": 0,
                        },
                        "financial_reports": [
                            {
                                "doc_id": doc_id,
                                "published_at": as_of,
                                "period_end": as_of,
                                "report_type": "FY",
                                "title": "测试年报",
                                "source": "cninfo",
                                "source_url": None,
                            },
                        ],
                        "announcements": [],
                    },
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return doc_id


class TrainingBackgroundServiceTests(unittest.IsolatedAsyncioTestCase):
    """验证 A1/B1/A2 令牌权限矩阵、`seq` 越界封锁与 `has_background` 轻提示。"""

    async def test_role_and_seq_isolation_matrix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = build_synthetic_workspace(Path(tmp))
            avatar_service = AvatarReadServiceImpl(LocalAvatarRepository(ws / "data"))
            dataset_repo = LocalFrozenDatasetRepository(ws / "dataset")
            state_repo = LocalExperimentStateRepository(ws / "training")
            eval_repo = LocalEvaluationShardRepository(ws / "training")
            snapshot_repo = LocalGenerationSnapshotRepository(
                ws / "training", ws / "agent" / "training" / "skill",
            )
            bg_read = BackgroundReadServiceImpl(
                LocalScenarioBackgroundRepository(ws),
                _FakeScenarioSvc(),  # type: ignore[arg-type]
            )
            train_bg = TrainingBackgroundServiceImpl(
                avatar_service, dataset_repo, state_repo, bg_read,
            )
            control = TrainingControlServiceImpl(
                avatar_service, dataset_repo, state_repo, eval_repo, snapshot_repo,
            )
            worker = TrainingWorkerServiceImpl(
                avatar_service,
                dataset_repo,
                state_repo,
                eval_repo,
                snapshot_repo,
                background_service=bg_read,
            )

            # 为 seq=1 和 seq=2 构造背景快照。
            ds_raw = json.loads((ws / "dataset" / "test_blogger" / "common_dataset.json").read_text(encoding="utf-8"))
            it1, it2 = ds_raw["items"][0], ds_raw["items"][1]
            doc1 = _attach_background_for_item(ws, "test_blogger", it1["bvid"], it1["cid"], "2021-06-07")
            doc2 = _attach_background_for_item(ws, "test_blogger", it2["bvid"], it2["cid"], "2021-06-08")

            # 初始化实验：warmup_end_step=0 让 Step 1 就签发 A1 + B1。
            init = await control.init_experiment(
                _AvatarId(1),
                _DatasetId("common_dataset"),
                InitExperimentParam(
                    experiment_id="exp-bg-test",
                    skill_version="v0.0.2",
                    warmup_end_step=0,
                    max_step=2,
                ),
            )
            prep = await control.prepare_step(
                _AvatarId(1), _ExpId("exp-bg-test"), PrepareStepParam(expected_revision=init.revision),
            )
            tokens = {t.role: t.dispatch_token for t in prep.step_progress.active_tokens}
            b1_tok = tokens[WorkerRole.B1_TRAINER]
            a1_tok = tokens[WorkerRole.A1_FORWARD_ACTOR]

            # 1. has_background 轻提示正确且不泄露视频标题。
            t_info = await worker.get_training_info(_AvatarId(1), _TokId(b1_tok), GetTrainingInfoParam())
            self.assertTrue(t_info.units[0].has_background)
            exam = await worker.get_exam_questions(_AvatarId(1), _TokId(a1_tok))
            self.assertTrue(exam.questions[0].has_background)
            self.assertNotIn("SECRET_TITLE_DO_NOT_LEAK", exam.model_dump_json())

            # 2. A1 可以查本分片 seq=1 的背景与 PDF，但严禁越界查未来 seq=2！
            ov = await train_bg.get_background_overview(_AvatarId(1), _TokId(a1_tok), 1)
            self.assertTrue(ov.available)
            self.assertEqual(ov.as_of, date(2021, 6, 7))
            self.assertNotIn("SECRET_TITLE_DO_NOT_LEAK", ov.model_dump_json())

            comp = await train_bg.get_company_background(_AvatarId(1), _TokId(a1_tok), 1, "万科A")
            self.assertIsNotNone(comp.markets[0].price_summary)
            prices = await train_bg.get_background_market_prices(
                _AvatarId(1), _TokId(a1_tok), 1, GetBackgroundMarketPricesParam(security_id="SZSE.000002"),
            )
            self.assertEqual(len(prices.bars), 1)
            pages = await train_bg.read_background_pdf_pages(
                _AvatarId(1), _TokId(a1_tok), 1, doc1, start_page=1, end_page=1,
            )
            self.assertIn("key_metric=12345", pages.pages[0].text)

            with self.assertRaises(TokenPermissionError):
                await train_bg.get_background_overview(_AvatarId(1), _TokId(a1_tok), 2)
            with self.assertRaises(LookupError):
                await train_bg.read_background_pdf_pages(
                    _AvatarId(1), _TokId(a1_tok), 1, doc2, start_page=1, end_page=1,
                )

            # 3. B1 同样严禁越界查未来 seq=2。
            with self.assertRaises(TokenPermissionError):
                await train_bg.get_background_overview(_AvatarId(1), _TokId(b1_tok), 2)

            # 4. A1 交卷核销后，旧 A1 令牌被拒，且派生的 A2 裁判令牌亦严禁读取背景！
            answers = [
                QuestionPredictionInput(key=q.key, answer="判断", reasoning="依据")
                for q in exam.questions
            ]
            await worker.submit_exam_predictions(
                _AvatarId(1), _TokId(a1_tok), SubmitPredictionsParam(answers=answers),
            )
            with self.assertRaises(TokenPermissionError):
                await train_bg.get_background_overview(_AvatarId(1), _TokId(a1_tok), 1)

            st = await control.get_experiment_status(_AvatarId(1), _ExpId("exp-bg-test"))
            a2_tok = next(
                t.dispatch_token for t in st.step_progress.active_tokens if t.role == WorkerRole.A2_FORWARD_JUDGE
            )
            with self.assertRaises(TokenPermissionError):
                await train_bg.get_background_overview(_AvatarId(1), _TokId(a2_tok), 1)


if __name__ == "__main__":
    unittest.main()
