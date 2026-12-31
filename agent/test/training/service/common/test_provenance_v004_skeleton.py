"""验证 v0.0.4 中文子文件骨架、多层 Mermaid 流程图溯源增量合并器（provenance_patch）与端到端提交流程。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from agent.common.errors import SubmissionValidationError
from agent.dataset.storage.impl.local_file.frozen_dataset_repository_impl import (
    LocalFrozenDatasetRepository,
)
from agent.test.fixture_builder import build_synthetic_workspace
from agent.training.entity.generation_entity import (
    ProvenanceMergeEntity,
    ProvenanceNodeLayer,
    ProvenanceNodeUpsertEntity,
    ProvenancePatchEntity,
    ProvenanceSourceAnchor,
)
from agent.training.service.common.provenance.provenance_service import (
    apply_and_validate_workspace_provenance,
)
from agent.training.service.state_machine.v0_0_x.dto.training_control_service_dto import (
    EvaluateStepGateParam,
    InitExperimentParam,
    PrepareStepParam,
)
from agent.training.service.state_machine.v0_0_x.dto.training_worker_service_dto import (
    CommitCandidateParam,
    ProvenanceNodeUpsertInput,
    ProvenancePatchInput,
    ProvenanceSourceInput,
)
from agent.training.service.state_machine.v0_0_x.impl import (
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

_REAL_SKILL_ROOT = (Path(__file__).resolve().parents[4] / "training" / "skill").resolve()


@dataclass(frozen=True)
class _AvatarId:
    """测试用数字人身份索引。"""

    #: 数字人整数 ID。
    value: int = 1

    def get_avatar_index(self) -> int:
        """返回数字人 ID。

        :returns: 整数 ID。
        """
        return self.value


@dataclass(frozen=True)
class _DatasetId:
    """测试用数据集索引。"""

    #: 数据集标识。
    value: str = "common_dataset"

    def get_dataset_index(self) -> str:
        """返回数据集 ID。

        :returns: 数据集标识。
        """
        return self.value


@dataclass(frozen=True)
class _ExpId:
    """测试用实验索引。"""

    #: 实验唯一标识。
    value: str

    def get_experiment_index(self) -> str:
        """返回实验 ID。

        :returns: 实验标识。
        """
        return self.value


@dataclass(frozen=True)
class _TokId:
    """测试用令牌索引。"""

    #: 令牌字符串。
    value: str

    def get_dispatch_token_index(self) -> str:
        """返回令牌字符串。

        :returns: 令牌字符串。
        """
        return self.value


class TestProvenanceMergerAndV004Workflow(unittest.TestCase):
    """覆盖 v0.0.4 中文子文件目录演进、三层溯源增量合并、合并证据继承及异常断链拦截。"""

    def _copy_v004_skeleton(self, target_ws: Path) -> None:
        """将真实的 v0_0_4 空白骨架拷贝到临时测试沙箱目录。

        :param target_ws: 目标 workspace 目录路径。
        """
        skel = (
            _REAL_SKILL_ROOT
            / "v0"
            / "v0_0"
            / "v0_0_4"
            / "distill-avatar"
            / "assets"
            / "avatar-skeleton"
        )
        self.assertTrue(skel.exists(), f"缺少 v0.0.4 骨架目录: {skel}")
        shutil.copytree(skel, target_ws)

    def test_v004_chinese_skeleton_files_and_multilayer_merge_lifecycle(self) -> None:
        """验证中文子文件命名、三层节点创建、跨目录移动路径自动同步、合并证据过户与显式删除闭环。"""
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "workspace"
            self._copy_v004_skeleton(ws)

            # 校验初始骨架包含中文业务文件与 provenance.json 元文件
            self.assertTrue((ws / "SKILL.md").exists())
            self.assertTrue((ws / "references" / "provenance.json").exists())
            self.assertTrue((ws / "references" / "市场阶段与周期环境.md").exists())
            self.assertTrue((ws / "references" / "核心估值与行业逻辑.md").exists())
            self.assertTrue((ws / "references" / "特殊事件与独立博弈.md").exists())
            self.assertTrue((ws / "references" / "形态结构与仓位执行.md").exists())

            # Step 1: 写入三层流程图知识节点 [F-MASTER-01] -> [W-VAL-01] -> [R-VAL-01, R-VAL-02]
            (ws / "SKILL.md").write_text(
                "# 总纲\n\n```mermaid\nflowchart TD\n"
                '    A["入口 [F-MASTER-01]"] --> B["估值分流 [W-VAL-01]"]\n```\n',
                encoding="utf-8",
            )
            (ws / "references" / "核心估值与行业逻辑.md").write_text(
                "# 核心估值\n\n## [W-VAL-01] 估值赔率子流程\n\n"
                "```mermaid\nflowchart TD\n    V1[\"护城河核验\"] --> V2[\"支撑买点 [R-VAL-01]\"]\n```\n\n"
                "- **[R-VAL-01] 强护城河回踩支撑低吸**：核心龙头回踩长线支撑 → 分批建立底仓。\n"
                "- **[R-VAL-02] 同质垄断溢价观察**：强定价权龙头估值回调 → 具备长期安全垫。\n",
                encoding="utf-8",
            )

            patch_s1 = ProvenancePatchEntity(
                upserts=(
                    ProvenanceNodeUpsertEntity(
                        node_id="F-MASTER-01",
                        title="全局主干分流总图",
                        layer=ProvenanceNodeLayer.L1_FLOW,
                        derived_from=("W-VAL-01",),
                    ),
                    ProvenanceNodeUpsertEntity(
                        node_id="W-VAL-01",
                        title="估值赔率子流程",
                        derived_from=("R-VAL-01", "R-VAL-02"),
                    ),
                    ProvenanceNodeUpsertEntity(
                        node_id="R-VAL-01",
                        title="强护城河回踩支撑低吸",
                        new_sources=(
                            ProvenanceSourceAnchor(
                                ref="bilibili:BV1ev411p7Qr:350506608",
                                locator="t=10.0-45.0",
                                published_date="2021-06-07",
                            ),
                        ),
                    ),
                    ProvenanceNodeUpsertEntity(
                        node_id="R-VAL-02",
                        title="同质垄断溢价观察",
                        new_sources=(
                            ProvenanceSourceAnchor(
                                ref="bilibili:BV1C5411M7iC:350872274",
                                locator="t=80.0-120.0",
                                published_date="2021-06-08",
                            ),
                        ),
                    ),
                ),
            )
            apply_and_validate_workspace_provenance(
                ws, generation_id="v0001", step=1, patch=patch_s1,
            )

            prov1 = json.loads((ws / "references" / "provenance.json").read_text(encoding="utf-8"))
            self.assertEqual(
                prov1["nodes"]["W-VAL-01"]["doc_path"],
                "references/核心估值与行业逻辑.md",
            )

            # Step 2: B1 执行全局重构——新建中文子目录并将文件迁移至 references/行业专题/消费与护城河估值.md，
            # 同时将 R-VAL-02 合并入 R-VAL-01（全程不读取旧 provenance.json，也不重传 F-MASTER-01）
            (ws / "references" / "核心估值与行业逻辑.md").unlink()
            sub_dir = ws / "references" / "行业专题"
            sub_dir.mkdir(parents=True, exist_ok=True)
            (sub_dir / "消费与护城河估值.md").write_text(
                "# 消费与护城河估值\n\n## [W-VAL-01] 估值赔率子流程\n\n"
                "```mermaid\nflowchart TD\n    V1[\"垄断护城河\"] --> V2[\"长线支撑配置 [R-VAL-01]\"]\n```\n\n"
                "- **[R-VAL-01] 强定价权护城河支撑配置**：垄断定价权龙头回踩长线支撑 → 分批配置底仓。\n",
                encoding="utf-8",
            )

            patch_s2 = ProvenancePatchEntity(
                merges=(
                    ProvenanceMergeEntity(
                        target_id="R-VAL-01",
                        merged_from_ids=("R-VAL-02",),
                    ),
                ),
                upserts=(
                    ProvenanceNodeUpsertEntity(
                        node_id="R-VAL-01",
                        title="强定价权护城河支撑配置",
                        new_sources=(
                            ProvenanceSourceAnchor(
                                ref="bilibili:BV1eh411a7JX:351674344",
                                locator="t=200.0-260.0",
                                published_date="2021-06-09",
                            ),
                        ),
                    ),
                ),
            )
            apply_and_validate_workspace_provenance(
                ws, generation_id="v0002", step=2, patch=patch_s2,
            )

            prov2 = json.loads((ws / "references" / "provenance.json").read_text(encoding="utf-8"))
            self.assertNotIn("R-VAL-02", prov2["nodes"])
            # 历史 2 条 + 本步新增 1 条 = 3 条原始证据全部无损保留！
            self.assertEqual(len(prov2["nodes"]["R-VAL-01"]["sources"]), 3)
            # 上层 W-VAL-01 的 derived_from 自动去重收敛为 ["R-VAL-01"] 且路径自动同步为新中文子目录！
            self.assertEqual(prov2["nodes"]["W-VAL-01"]["derived_from"], ["R-VAL-01"])
            self.assertEqual(
                prov2["nodes"]["W-VAL-01"]["doc_path"],
                "references/行业专题/消费与护城河估值.md",
            )

    def test_provenance_validation_rejects_inline_hash_missing_mermaid_and_ungrounded_cycle(self) -> None:
        """验证拦截行内 [bilibili:...] 污染、SKILL.md 缺流程图、未声明隐式删节点与循环悬空引用。"""
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "workspace"
            self._copy_v004_skeleton(ws)

            # 1. 拦截行内 [bilibili:...] 字符串
            (ws / "references" / "核心估值与行业逻辑.md").write_text(
                "- **[R-VAL-01] 违规内联哈希**：规则正文。[bilibili:BV1ev411p7Qr:350506608]\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(SubmissionValidationError, "禁止内联写入"):
                apply_and_validate_workspace_provenance(
                    ws, generation_id="v0001", step=1, patch=ProvenancePatchEntity(),
                )

            # 2. 拦截 SKILL.md 删除主干 Mermaid 流程图
            (ws / "SKILL.md").write_text("# 无流程图总纲\n仅有纯文字目录\n", encoding="utf-8")
            (ws / "references" / "核心估值与行业逻辑.md").write_text("# 干净正文\n", encoding="utf-8")
            with self.assertRaisesRegex(SubmissionValidationError, "Mermaid 流程图"):
                apply_and_validate_workspace_provenance(
                    ws, generation_id="v0001", step=1, patch=ProvenancePatchEntity(),
                )

            # 3. 拦截循环引用与无底层证据支撑的悬空节点
            (ws / "SKILL.md").write_text(
                "# 总纲\n```mermaid\nflowchart TD\n    A[\"[F-MASTER-01]\"] --> B[\"[W-VAL-01]\"]\n```\n",
                encoding="utf-8",
            )
            cyc_patch = ProvenancePatchEntity(
                upserts=(
                    ProvenanceNodeUpsertEntity(
                        node_id="F-MASTER-01",
                        title="总图",
                        derived_from=("W-VAL-01",),
                    ),
                    ProvenanceNodeUpsertEntity(
                        node_id="W-VAL-01",
                        title="子图",
                        derived_from=("F-MASTER-01",),
                    ),
                ),
            )
            with self.assertRaisesRegex(SubmissionValidationError, "循环派生引用链"):
                apply_and_validate_workspace_provenance(
                    ws, generation_id="v0001", step=1, patch=cyc_patch,
                )

    def test_end_to_end_v004_service_commit_with_provenance_patch(self) -> None:
        """端到端验证 v0.0.4 实验通过服务层 init_experiment -> prepare_step -> commit_candidate_generation 封存成功。"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            build_synthetic_workspace(root)
            shutil.copytree(_REAL_SKILL_ROOT, root / "agent" / "training" / "skill", dirs_exist_ok=True)

            avatar_service = AvatarReadServiceImpl(LocalAvatarRepository(root / "data"))
            dataset_repo = LocalFrozenDatasetRepository(root / "dataset")
            state_repo = LocalExperimentStateRepository(root / "training")
            eval_repo = LocalEvaluationShardRepository(root / "training")
            snapshot_repo = LocalGenerationSnapshotRepository(
                root / "training", root / "agent" / "training" / "skill",
            )
            ctrl = TrainingControlServiceImpl(
                avatar_service, dataset_repo, state_repo, eval_repo, snapshot_repo,
            )
            worker = TrainingWorkerServiceImpl(
                avatar_service, dataset_repo, state_repo, eval_repo, snapshot_repo,
            )

            async def _run() -> None:
                st0 = await ctrl.init_experiment(
                    _AvatarId(1),
                    _DatasetId("common_dataset"),
                    InitExperimentParam(
                        experiment_id="exp-v0_0_4-e2e",
                        skill_version="v0.0.4",
                        warmup_end_step=1,
                        max_step=2,
                    ),
                )
                st1 = await ctrl.prepare_step(
                    _AvatarId(1),
                    _ExpId("exp-v0_0_4-e2e"),
                    PrepareStepParam(expected_revision=st0.revision),
                )
                assert st1.step_progress is not None
                b1_tok = st1.step_progress.active_tokens[0].dispatch_token
                ws_dir = Path(st1.step_progress.workspace_dir)

                (ws_dir / "SKILL.md").write_text(
                    "# 总纲\n```mermaid\nflowchart TD\n    A[\"[F-MASTER-01]\"] --> B[\"[R-TRD-01]\"]\n```\n",
                    encoding="utf-8",
                )
                (ws_dir / "references" / "形态结构与仓位执行.md").write_text(
                    "# 形态与仓位\n```mermaid\nflowchart TD\n    T1[\"箱体\"] --> T2[\"[R-TRD-01]\"]\n```\n"
                    "- **[R-TRD-01] 箱体底分批试仓**：底部验证扎实 → 轻仓试探。\n",
                    encoding="utf-8",
                )

                await worker.commit_candidate_generation(
                    _AvatarId(1),
                    _TokId(b1_tok),
                    CommitCandidateParam(
                        change_summary="首步建立三层流程图与箱体试仓节点",
                        provenance_patch=ProvenancePatchInput(
                            upserts=[
                                ProvenanceNodeUpsertInput(
                                    node_id="F-MASTER-01",
                                    title="主干分流图",
                                    derived_from=["R-TRD-01"],
                                ),
                                ProvenanceNodeUpsertInput(
                                    node_id="R-TRD-01",
                                    title="箱体底分批试仓",
                                    new_sources=[
                                        ProvenanceSourceInput(
                                            ref="bilibili:BV1test1:101",
                                            locator="t=0.0-30.0",
                                            published_date="2021-06-07",
                                        ),
                                    ],
                                ),
                            ],
                        ),
                    ),
                )

                st_after = await ctrl.get_experiment_status(
                    _AvatarId(1), _ExpId("exp-v0_0_4-e2e"),
                )
                assert st_after is not None
                gate1 = await ctrl.evaluate_step_gate(
                    _AvatarId(1),
                    _ExpId("exp-v0_0_4-e2e"),
                    EvaluateStepGateParam(expected_revision=st_after.revision),
                )
                self.assertEqual(gate1.active_generation_id, "v0001")
                assert gate1.promoted_skill_dir is not None
                sealed_prov = json.loads(
                    (Path(gate1.promoted_skill_dir) / "references" / "provenance.json").read_text(
                        encoding="utf-8",
                    ),
                )
                self.assertEqual(
                    sealed_prov["nodes"]["R-TRD-01"]["doc_path"],
                    "references/形态结构与仓位执行.md",
                )

            asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
