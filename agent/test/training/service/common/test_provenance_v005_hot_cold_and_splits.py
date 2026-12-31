"""验证 v0.0.5 冷热双文件溯源滑窗保鲜、规则一拆多（splits）血缘流转、Markdown 标题自动同步与审计索引落盘。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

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
    ProvenanceSplitEntity,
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
    ProvenanceSplitInput,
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

_REPO_ROOT = Path(__file__).resolve().parents[5]
_REAL_SKILL_ROOT = (_REPO_ROOT / "agent" / "training" / "skill").resolve()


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
    """测试用数据集身份索引。"""

    #: 数据集标识。
    value: str = "common_dataset"

    def get_dataset_index(self) -> str:
        """返回数据集标识。

        :returns: 数据集 ID。
        """
        return self.value


@dataclass(frozen=True)
class _ExpId:
    """测试用实验身份索引。"""

    #: 实验标识。
    value: str

    def get_experiment_index(self) -> str:
        """返回实验标识。

        :returns: 实验 ID。
        """
        return self.value


@dataclass(frozen=True)
class _TokId:
    """测试用派工令牌索引。"""

    #: 令牌字符串。
    value: str

    def get_dispatch_token_index(self) -> str:
        """返回令牌字符串。

        :returns: 令牌字符串。
        """
        return self.value


class TestProvenanceV005HotColdAndSplits(unittest.TestCase):
    """覆盖 v0.0.5 冷热双文件滑窗保鲜、冷门规则不断根、标题自动同步、splits 拆分及端到端服务提交。"""

    def _copy_v005_skeleton(self, target_ws: Path) -> None:
        """复制真实 v0_0_5 初始骨架到临时沙箱目录。

        :param target_ws: 目标 workspace 路径。
        """
        skel = (
            _REAL_SKILL_ROOT
            / "v0"
            / "v0_0"
            / "v0_0_5"
            / "distill-avatar"
            / "assets"
            / "avatar-skeleton"
        )
        self.assertTrue(skel.exists(), f"缺少 v0.0.5 骨架目录: {skel}")
        shutil.copytree(skel, target_ws)

    def test_hot_cold_recency_window_and_dormant_rule_never_ungrounded(self) -> None:
        """验证单节点 30 天 + Top-5 热窗口裁剪，且 3 个月未更新的冷门规则锚定自身最新日期不断根。"""
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "workspace"
            self._copy_v005_skeleton(ws)

            self.assertTrue((ws / "references" / "provenance.json").exists())
            self.assertTrue((ws / "references" / "provenance_archive.json").exists())

            (ws / "SKILL.md").write_text(
                "# 总纲\n## 2. [F-MASTER-01] 三轨主干分流图\n```mermaid\nflowchart TD\n"
                '    A["入口 [F-MASTER-01]"] --> B["估值 [W-VAL-01]"]\n```\n',
                encoding="utf-8",
            )
            (ws / "references" / "核心估值与行业逻辑.md").write_text(
                "# 核心估值\n## [W-VAL-01] 估值赔率子流程\n```mermaid\nflowchart TD\n"
                '    V0["评估"] --> V1["高频规则 [R-VAL-01]"]\n'
                '    V0 --> V2["三个月前冷门规则 [R-VAL-02]"]\n```\n\n'
                "- **[R-VAL-01] 刚需护城河防守底仓**：业绩稳健刚需龙头 → 可作震荡期防守底仓。\n"
                "- **[R-VAL-02] 早期冷门定增排雷**：低价频繁定增股 → 散户拥挤回避长线。\n",
                encoding="utf-8",
            )

            # R-VAL-01 跨越 60 天共 7 条引用：
            # 最新引用为 2021-09-10；距其 30 天内（>= 2021-08-11）有 6 条，超出 30 天有 1 条（2021-07-01）
            # 热文件应保留最新 5 条（2021-08-20 ~ 2021-09-10），其余 2 条（2021-07-01 与 2021-08-12）应归档入冷文件！
            # R-VAL-02 仅有 1 条三个月前（2021-06-05）的引用：因锚定自身最新日期，必须稳稳留在热文件不断根！
            r1_sources = (
                ProvenanceSourceAnchor("bilibili:BV1old1:1", "t=1-10", "2021-07-01"),
                ProvenanceSourceAnchor("bilibili:BV1in1:2", "t=1-10", "2021-08-12"),
                ProvenanceSourceAnchor("bilibili:BV1in2:3", "t=1-10", "2021-08-20"),
                ProvenanceSourceAnchor("bilibili:BV1in3:4", "t=1-10", "2021-08-25"),
                ProvenanceSourceAnchor("bilibili:BV1in4:5", "t=1-10", "2021-09-01"),
                ProvenanceSourceAnchor("bilibili:BV1in5:6", "t=1-10", "2021-09-05"),
                ProvenanceSourceAnchor("bilibili:BV1in6:7", "t=1-10", "2021-09-10"),
            )
            patch = ProvenancePatchEntity(
                upserts=(
                    ProvenanceNodeUpsertEntity(
                        node_id="F-MASTER-01",
                        derived_from=("W-VAL-01",),
                    ),
                    ProvenanceNodeUpsertEntity(
                        node_id="W-VAL-01",
                        derived_from=("R-VAL-01", "R-VAL-02"),
                    ),
                    ProvenanceNodeUpsertEntity(
                        node_id="R-VAL-01",
                        new_sources=r1_sources,
                    ),
                    ProvenanceNodeUpsertEntity(
                        node_id="R-VAL-02",
                        new_sources=(
                            ProvenanceSourceAnchor("bilibili:BV1dormant:9", "t=5-20", "2021-06-05"),
                        ),
                    ),
                ),
            )
            apply_and_validate_workspace_provenance(
                ws, generation_id="v0005", step=5, patch=patch,
            )

            hot_doc = json.loads((ws / "references" / "provenance.json").read_text(encoding="utf-8"))
            cold_doc = json.loads(
                (ws / "references" / "provenance_archive.json").read_text(encoding="utf-8"),
            )

            hot_r1_dates = [s["date"] for s in hot_doc["nodes"]["R-VAL-01"]["sources"]]
            self.assertEqual(
                hot_r1_dates,
                ["2021-08-20", "2021-08-25", "2021-09-01", "2021-09-05", "2021-09-10"],
            )
            cold_r1_dates = [
                s["date"] for s in cold_doc["archived_node_sources"]["R-VAL-01"]
            ]
            self.assertEqual(cold_r1_dates, ["2021-07-01", "2021-08-12"])

            # 冷门规则 R-VAL-02 自身最新引用虽在 6 月，依然 100% 保留在热文件中不断根
            self.assertEqual(len(hot_doc["nodes"]["R-VAL-02"]["sources"]), 1)
            self.assertEqual(hot_doc["nodes"]["R-VAL-02"]["sources"][0]["date"], "2021-06-05")
            self.assertNotIn("R-VAL-02", cold_doc["archived_node_sources"])

            # 同时验证未显式传 title 时已从 Markdown 标题行与加粗规则行自动提取中文标题
            self.assertEqual(hot_doc["nodes"]["F-MASTER-01"]["title"], "三轨主干分流图")
            self.assertEqual(hot_doc["nodes"]["R-VAL-01"]["title"], "刚需护城河防守底仓")

    def test_rule_splits_live_title_sync_and_retired_snapshots(self) -> None:
        """验证大杂烩规则一拆多（splits）、上游 derived_from 自动展开、标题改写自动同步与冷归档退场快照。"""
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "workspace"
            self._copy_v005_skeleton(ws)

            (ws / "SKILL.md").write_text(
                "# 总纲\n## [F-MASTER-01] 主干图\n```mermaid\nflowchart TD\n"
                '    A["[F-MASTER-01]"] --> B["[W-TRD-01]"]\n```\n',
                encoding="utf-8",
            )
            (ws / "references" / "形态结构与仓位执行.md").write_text(
                "# 形态与仓位\n## [W-TRD-01] 形态执行子流程\n```mermaid\nflowchart TD\n"
                '    T0["评估"] --> T1["[R-TRD-02]"]\n    T0 --> T2["[R-TRD-09]"]\n```\n\n'
                "- **[R-TRD-02] 箱体W底与三分法大杂烩旧标题**：混合了W底与三分法两条逻辑。\n"
                "- **[R-TRD-09] 待淘汰旧规则**：早期临时碎片规则。\n",
                encoding="utf-8",
            )

            apply_and_validate_workspace_provenance(
                ws,
                generation_id="v0001",
                step=1,
                patch=ProvenancePatchEntity(
                    upserts=(
                        ProvenanceNodeUpsertEntity("F-MASTER-01", derived_from=("W-TRD-01",)),
                        ProvenanceNodeUpsertEntity(
                            "W-TRD-01", derived_from=("R-TRD-02", "R-TRD-09"),
                        ),
                        ProvenanceNodeUpsertEntity(
                            "R-TRD-02",
                            new_sources=(
                                ProvenanceSourceAnchor("bilibili:BV1s1:10", "t=10-50", "2021-06-08"),
                                ProvenanceSourceAnchor("bilibili:BV1s2:11", "t=60-90", "2021-06-09"),
                            ),
                        ),
                        ProvenanceNodeUpsertEntity(
                            "R-TRD-09",
                            new_sources=(
                                ProvenanceSourceAnchor("bilibili:BV1s3:12", "t=1-20", "2021-06-09"),
                            ),
                        ),
                    ),
                ),
            )

            # Step 2: 将大杂烩 R-TRD-02 拆分为保留编号的 R-TRD-02（改新标题并绑定新精准源）与新拆出的 R-TRD-26（不传新源，验证自动保底接地），
            # 并删除废弃的 R-TRD-09；注意此处故意不重传 W-TRD-01 的 derived_from（仅移除 R-TRD-09 后测试自动展开与合并）
            (ws / "references" / "形态结构与仓位执行.md").write_text(
                "# 形态与仓位\n## [W-TRD-01] 形态分叉与风控子流程\n```mermaid\nflowchart TD\n"
                '    T0{"形态分叉"} -- "双底长矩形" --> T1["[R-TRD-02]"]\n'
                '    T0 -- "回撤三分位" --> T2["[R-TRD-26]"]\n```\n\n'
                "- **[R-TRD-02] W底双底验证与长矩形中位右侧配置**：双底水平验证后在箱体中位安全买入。\n"
                "- **[R-TRD-26] 三分法回撤强弱定性与多均线共振支撑**：1/3弱回调、2/3强回调防守。\n",
                encoding="utf-8",
            )

            # 先单独测试 splits 自动把 W-TRD-01 的 derived_from 中 R-TRD-02 展开为 [R-TRD-02, R-TRD-26]，同时将 R-TRD-09 并入 R-TRD-26
            apply_and_validate_workspace_provenance(
                ws,
                generation_id="v0002",
                step=2,
                patch=ProvenancePatchEntity(
                    splits=(
                        ProvenanceSplitEntity(
                            source_id="R-TRD-02",
                            into_ids=("R-TRD-02", "R-TRD-26"),
                        ),
                    ),
                    merges=(
                        ProvenanceMergeEntity(
                            target_id="R-TRD-26",
                            merged_from_ids=("R-TRD-09",),
                        ),
                    ),
                    upserts=(
                        ProvenanceNodeUpsertEntity(
                            node_id="R-TRD-02",
                            new_sources=(
                                ProvenanceSourceAnchor(
                                    "bilibili:BV1weigao:20", "t=1611-1749", "2021-06-10",
                                ),
                            ),
                        ),
                    ),
                ),
            )

            hot2 = json.loads((ws / "references" / "provenance.json").read_text(encoding="utf-8"))
            cold2 = json.loads(
                (ws / "references" / "provenance_archive.json").read_text(encoding="utf-8"),
            )

            # 1. 标题全部自动与 Markdown 最新标题同步（包括未传 upserts 的 W-TRD-01 与 R-TRD-26！）
            self.assertEqual(hot2["nodes"]["W-TRD-01"]["title"], "形态分叉与风控子流程")
            self.assertEqual(
                hot2["nodes"]["R-TRD-02"]["title"],
                "W底双底验证与长矩形中位右侧配置",
            )
            self.assertEqual(
                hot2["nodes"]["R-TRD-26"]["title"],
                "三分法回撤强弱定性与多均线共振支撑",
            )

            # 2. 上层 W-TRD-01 的 derived_from 自动展开并去重为 ["R-TRD-02", "R-TRD-26"]
            self.assertEqual(
                hot2["nodes"]["W-TRD-01"]["derived_from"],
                ["R-TRD-02", "R-TRD-26"],
            )

            # 3. R-TRD-02 热文件仅保留新指定的精准锚点，不再背负拆分前的旧混合列表；R-TRD-26 正常接地
            self.assertEqual(len(hot2["nodes"]["R-TRD-02"]["sources"]), 1)
            self.assertEqual(
                hot2["nodes"]["R-TRD-02"]["sources"][0]["ref"],
                "bilibili:BV1weigao:20",
            )
            self.assertGreaterEqual(len(hot2["nodes"]["R-TRD-26"]["sources"]), 1)

            # 4. 冷归档 retired_nodes 完整保留了拆分前 R-TRD-02（2 条原证据）与被合并前 R-TRD-09 的历史快照
            self.assertIn("R-TRD-02", cold2["retired_nodes"])
            self.assertEqual(cold2["retired_nodes"]["R-TRD-02"][0]["reason"], "SPLIT")
            self.assertEqual(len(cold2["retired_nodes"]["R-TRD-02"][0]["sources"]), 2)
            self.assertIn("R-TRD-09", cold2["retired_nodes"])
            self.assertEqual(cold2["retired_nodes"]["R-TRD-09"][0]["reason"], "MERGED")

    def test_end_to_end_v005_service_commit_and_audit_log_index(self) -> None:
        """端到端验证 v0.0.5 服务层提交 splits 补丁晋升成功，且 audit_subagent.py 正确落盘会话索引。"""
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
                        experiment_id="exp-v0_0_5-e2e",
                        skill_version="v0.0.5",
                        warmup_end_step=2,
                        max_step=2,
                    ),
                )
                # Step 1 warmup
                st1 = await ctrl.prepare_step(
                    _AvatarId(1),
                    _ExpId("exp-v0_0_5-e2e"),
                    PrepareStepParam(expected_revision=st0.revision),
                )
                assert st1.step_progress is not None
                b1_tok1 = st1.step_progress.active_tokens[0].dispatch_token
                ws1 = Path(st1.step_progress.workspace_dir)

                (ws1 / "SKILL.md").write_text(
                    "# 总纲\n## [F-MASTER-01] 三轨主干图\n```mermaid\nflowchart TD\n"
                    '    A["[F-MASTER-01]"] --> B["[W-TRD-01]"]\n```\n',
                    encoding="utf-8",
                )
                (ws1 / "references" / "形态结构与仓位执行.md").write_text(
                    "# 形态\n## [W-TRD-01] 形态子流程\n```mermaid\nflowchart TD\n"
                    '    T0["入口"] --> T1["[R-TRD-01]"]\n```\n'
                    "- **[R-TRD-01] 初始复合形态规则**：合并了两种底部形态。\n",
                    encoding="utf-8",
                )
                await worker.commit_candidate_generation(
                    _AvatarId(1),
                    _TokId(b1_tok1),
                    CommitCandidateParam(
                        change_summary="Step 1 初始化规则",
                        provenance_patch=ProvenancePatchInput(
                            upserts=[
                                ProvenanceNodeUpsertInput(
                                    node_id="F-MASTER-01", derived_from=["W-TRD-01"],
                                ),
                                ProvenanceNodeUpsertInput(
                                    node_id="W-TRD-01", derived_from=["R-TRD-01"],
                                ),
                                ProvenanceNodeUpsertInput(
                                    node_id="R-TRD-01",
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
                st1_done = await ctrl.get_experiment_status(
                    _AvatarId(1), _ExpId("exp-v0_0_5-e2e"),
                )
                assert st1_done is not None
                g1 = await ctrl.evaluate_step_gate(
                    _AvatarId(1),
                    _ExpId("exp-v0_0_5-e2e"),
                    EvaluateStepGateParam(expected_revision=st1_done.revision),
                )

                # Step 2 warmup: 测试通过 DTO 传入 splits 拆分 R-TRD-01 -> [R-TRD-01, R-TRD-02]
                st2 = await ctrl.prepare_step(
                    _AvatarId(1),
                    _ExpId("exp-v0_0_5-e2e"),
                    PrepareStepParam(expected_revision=g1.revision),
                )
                assert st2.step_progress is not None
                b1_tok2 = st2.step_progress.active_tokens[0].dispatch_token
                ws2 = Path(st2.step_progress.workspace_dir)
                (ws2 / "references" / "形态结构与仓位执行.md").write_text(
                    "# 形态\n## [W-TRD-01] 形态真分叉子流程\n```mermaid\nflowchart TD\n"
                    '    T0{"分叉"} --> T1["[R-TRD-01]"]\n    T0 --> T2["[R-TRD-02]"]\n```\n'
                    "- **[R-TRD-01] W底长矩形配置**：双底验证安全。\n"
                    "- **[R-TRD-02] 空间收敛趋势线低吸**：高低点收敛低吸。\n",
                    encoding="utf-8",
                )
                await worker.commit_candidate_generation(
                    _AvatarId(1),
                    _TokId(b1_tok2),
                    CommitCandidateParam(
                        change_summary="Step 2 拆分复合形态规则",
                        provenance_patch=ProvenancePatchInput(
                            splits=[
                                ProvenanceSplitInput(
                                    source_id="R-TRD-01",
                                    into_ids=["R-TRD-01", "R-TRD-02"],
                                ),
                            ],
                            upserts=[
                                ProvenanceNodeUpsertInput(
                                    node_id="R-TRD-02",
                                    new_sources=[
                                        ProvenanceSourceInput(
                                            ref="bilibili:BV1test2:102",
                                            locator="t=15.0-45.0",
                                            published_date="2021-06-08",
                                        ),
                                    ],
                                ),
                            ],
                        ),
                    ),
                )
                st2_done = await ctrl.get_experiment_status(
                    _AvatarId(1), _ExpId("exp-v0_0_5-e2e"),
                )
                assert st2_done is not None
                g2 = await ctrl.evaluate_step_gate(
                    _AvatarId(1),
                    _ExpId("exp-v0_0_5-e2e"),
                    EvaluateStepGateParam(expected_revision=st2_done.revision),
                )
                assert g2.promoted_skill_dir is not None
                promoted_refs = Path(g2.promoted_skill_dir) / "references"
                self.assertTrue((promoted_refs / "provenance.json").exists())
                self.assertTrue((promoted_refs / "provenance_archive.json").exists())
                arch = json.loads(
                    (promoted_refs / "provenance_archive.json").read_text(encoding="utf-8"),
                )
                self.assertIn("R-TRD-01", arch["retired_nodes"])

            asyncio.run(_run())

            # 验证 audit_subagent.py --shard-id 与 --audit-log-out 落盘索引
            fake_conv_dir = (
                root
                / "brain"
                / "11111111-2222-3333-4444-555555555555"
                / ".system_generated"
                / "logs"
            )
            fake_conv_dir.mkdir(parents=True, exist_ok=True)
            fake_log = fake_conv_dir / "transcript.jsonl"
            fake_log.write_text(
                json.dumps(
                    {
                        "step_index": 1,
                        "type": "PLANNER_RESPONSE",
                        "tool_calls": [
                            {
                                "name": "call_mcp_tool",
                                "args": {
                                    "ServerName": "valkyrie-training-v0-0",
                                    "ToolName": "get_scoring_packet",
                                },
                            },
                        ],
                    },
                )
                + "\n",
                encoding="utf-8",
            )
            audit_out = root / "steps" / "step_0001" / "subagent_audit.jsonl"
            audit_script = _REPO_ROOT / "agent" / "skill" / "train-avatar" / "scripts" / "audit_subagent.py"
            proc = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(audit_script),
                    "--log",
                    str(fake_log),
                    "--role",
                    "A2_FORWARD_JUDGE",
                    "--mcp-server",
                    "valkyrie-training-v0-0",
                    "--shard-id",
                    "fwd_a_01_j01",
                    "--audit-log-out",
                    str(audit_out),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            self.assertTrue(audit_out.exists())
            logged = json.loads(audit_out.read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(logged["subagent_id"], "11111111-2222-3333-4444-555555555555")
            self.assertEqual(logged["shard_id"], "fwd_a_01_j01")
            self.assertTrue(logged["passed"])


if __name__ == "__main__":
    unittest.main()
