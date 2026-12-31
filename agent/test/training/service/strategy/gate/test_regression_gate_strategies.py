"""验证可插拔训后历史回归门禁策略、@deprecated 弃用标注、告警期冻结防阴跌与旧实验反序列化兼容。"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import unittest
import warnings

from agent.training.entity.evaluation_entity import (
    ExperimentLedgerEntity,
    GateDecisionKind,
    StepGateDecisionEntity,
)
from agent.training.entity.experiment_entity import (
    GatePolicyEntity,
    RegressionGateStrategyCode,
)
from agent.training.service.strategy.gate.regression_gate.dto.regression_gate_strategy_dto import (
    EvaluateRegressionGateParam,
)
from agent.training.service.strategy.gate.regression_gate.impl.ema_frozen_patience_gate_strategy import (
    EmaFrozenPatienceGateStrategy,
)
from agent.training.service.strategy.gate.regression_gate.impl.gaussian_lcb_patience_gate_strategy import (
    GaussianLcbPatienceGateStrategy,
)
from agent.training.service.strategy.gate.regression_gate.impl.legacy_max_drop_gate_strategy import (
    LegacyMaxDropGateStrategy,
)
from agent.training.service.strategy.gate.regression_gate.impl.regression_gate_strategy_registry import (
    build_default_regression_gate_strategies,
    index_regression_gate_strategies,
    resolve_regression_gate_strategy,
)
from agent.training.service.state_machine.v0_0_x.dto.training_control_service_dto import (
    GatePolicySpec,
)
from agent.training.storage.impl.local_file.experiment_state_repository_impl import (
    LocalExperimentStateRepository,
)
from agent.training.storage.impl.local_file.generation_snapshot_repository_impl import (
    LocalGenerationSnapshotRepository,
)

_V002_REAL_REG_SCORES = (
    0.8125,
    0.796875,
    0.765625,
    0.734375,
    0.71875,
    0.796875,
    0.9375,
    0.765625,
)


def _make_ledger(scores: tuple[float, ...], *, effective_q: int = 8) -> ExperimentLedgerEntity:
    """用给定回归得分序列构造历史已晋升账本实体。

    :param scores: 按步序排列的历史回归均分元组。
    :param effective_q: 每步有效回归题数。
    :returns: 构造完成的账本实体。
    """
    now = datetime.now(timezone.utc)
    entries = tuple(
        StepGateDecisionEntity(
            step=idx + 2,
            decision=GateDecisionKind.PROMOTE,
            generation_id=f"v{idx + 2:04d}",
            forward_score=0.75,
            forward_effective_questions=10,
            regression_score=val,
            regression_effective_questions=effective_q,
            reason=None,
            decided_at=now,
        )
        for idx, val in enumerate(scores)
    )
    return ExperimentLedgerEntity(entries=entries)


def _make_policy(
    strategy: RegressionGateStrategyCode,
    *,
    warmup: int = 3,
    patience: int = 3,
    max_drop: float = 0.15,
    min_score: float = 0.20,
    alpha: float = 0.30,
    z: float = 1.80,
    sigma_floor: float = 0.05,
) -> GatePolicyEntity:
    """构造指定回归门禁策略与超参的门禁策略实体。

    :param strategy: 目标策略编码。
    :param warmup: 启用相对退化控制界前的预热步数。
    :param patience: 连续破界容忍步数。
    :param max_drop: 最大回撤幅度。
    :param min_score: 绝对最低合格线。
    :param alpha: EWMA 平滑系数。
    :param z: 正态标准差倍数。
    :param sigma_floor: 标准差保底下限。
    :returns: 不可变门禁策略实体。
    """
    return GatePolicyEntity(
        actor_shard_size=8,
        judge_shard_size=5,
        regression_sample_size=8,
        min_effective_questions=3,
        min_regression_questions=3,
        regression_drop_warmup_steps=warmup,
        forward_pass_score=0.10,
        max_forward_fail_streak=3,
        regression_min_score=min_score,
        regression_max_drop=max_drop,
        general_window_cap=60,
        regression_gate_strategy=strategy,
        regression_patience=patience,
        regression_ema_alpha=alpha,
        regression_z_multiplier=z,
        regression_sigma_floor=sigma_floor,
    )


class TestRegressionGateStrategies(unittest.TestCase):
    """覆盖三套回归门禁策略行为、弃用标注、注册表与旧实验兼容反序列化测试。"""

    def test_deprecated_annotation_and_registry_codes(self) -> None:
        """验证旧策略带有 PEP 702 @deprecated 标注且全部内置策略编码唯一可解析。"""
        self.assertTrue(hasattr(LegacyMaxDropGateStrategy, "__deprecated__"))
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", DeprecationWarning)
            legacy = LegacyMaxDropGateStrategy()
        self.assertTrue(any(issubclass(w.category, DeprecationWarning) for w in caught))
        self.assertEqual(legacy.get_code(), RegressionGateStrategyCode.LEGACY_MAX_DROP)

        registry = build_default_regression_gate_strategies()
        self.assertEqual(
            set(registry.keys()),
            {
                RegressionGateStrategyCode.LEGACY_MAX_DROP,
                RegressionGateStrategyCode.EMA_FROZEN_PATIENCE,
                RegressionGateStrategyCode.GAUSSIAN_LCB_PATIENCE,
            },
        )
        resolved = resolve_regression_gate_strategy(
            RegressionGateStrategyCode.GAUSSIAN_LCB_PATIENCE, registry,
        )
        self.assertIsInstance(resolved, GaussianLcbPatienceGateStrategy)

        with self.assertRaises(ValueError):
            index_regression_gate_strategies(
                [GaussianLcbPatienceGateStrategy(), GaussianLcbPatienceGateStrategy()],
            )

    def test_real_v002_step9_legacy_halts_but_new_strategies_pass(self) -> None:
        """回放 v0.0.2 真实 Step 2..9 回归序列：旧策略在 Step 9 误熔断，两套新策略均正常放行。"""
        ledger_before_step9 = _make_ledger(_V002_REAL_REG_SCORES[:-1])
        step9_score = _V002_REAL_REG_SCORES[-1]

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            legacy = LegacyMaxDropGateStrategy()
        legacy_res = legacy.evaluate(
            EvaluateRegressionGateParam(
                step=9,
                current_regression_score=step9_score,
                current_effective_questions=8,
                gate_policy=_make_policy(
                    RegressionGateStrategyCode.LEGACY_MAX_DROP, warmup=2, patience=1,
                ),
                ledger=ledger_before_step9,
            ),
        )
        self.assertTrue(legacy_res.should_halt)
        self.assertIn("0.9375", legacy_res.halt_reason or "")

        gauss_res = GaussianLcbPatienceGateStrategy().evaluate(
            EvaluateRegressionGateParam(
                step=9,
                current_regression_score=step9_score,
                current_effective_questions=8,
                gate_policy=_make_policy(RegressionGateStrategyCode.GAUSSIAN_LCB_PATIENCE),
                ledger=ledger_before_step9,
            ),
        )
        self.assertFalse(gauss_res.should_halt)
        self.assertEqual(gauss_res.regression_breach_streak, 0)
        self.assertIsNotNone(gauss_res.dynamic_threshold)
        self.assertLess(gauss_res.dynamic_threshold or 1.0, step9_score)

        ema_res = EmaFrozenPatienceGateStrategy().evaluate(
            EvaluateRegressionGateParam(
                step=9,
                current_regression_score=step9_score,
                current_effective_questions=8,
                gate_policy=_make_policy(RegressionGateStrategyCode.EMA_FROZEN_PATIENCE),
                ledger=ledger_before_step9,
            ),
        )
        self.assertFalse(ema_res.should_halt)
        self.assertEqual(ema_res.regression_breach_streak, 0)

    def test_gaussian_alert_freeze_blocks_boiling_frog_and_recovers_on_noise(self) -> None:
        """验证动态正态策略在偶发单步下跌后可自动清零恢复，且告警冻结能阻断连续阴跌。"""
        strategy = GaussianLcbPatienceGateStrategy()
        pol = _make_policy(RegressionGateStrategyCode.GAUSSIAN_LCB_PATIENCE, patience=3)

        # 3 步健康预热 + 1 步健康运行
        healthy = (0.80, 0.80, 0.80, 0.80)
        # 第 1 次跌破下界（0.65 < 0.71）：记 streak=1 但放行
        r1 = strategy.evaluate(
            EvaluateRegressionGateParam(
                step=6,
                current_regression_score=0.65,
                current_effective_questions=8,
                gate_policy=pol,
                ledger=_make_ledger(healthy),
            ),
        )
        self.assertFalse(r1.should_halt)
        self.assertEqual(r1.regression_breach_streak, 1)
        frozen_lcl = r1.dynamic_threshold

        # 若下一步恢复至健康线以上（0.80），streak 归零
        r_recover = strategy.evaluate(
            EvaluateRegressionGateParam(
                step=7,
                current_regression_score=0.80,
                current_effective_questions=8,
                gate_policy=pol,
                ledger=_make_ledger((*healthy, 0.65)),
            ),
        )
        self.assertFalse(r_recover.should_halt)
        self.assertEqual(r_recover.regression_breach_streak, 0)

        # 若持续阴跌（0.65 -> 0.63 -> 0.62），阈值保持冻结不被拽低，第 3 步精准熔断
        r2 = strategy.evaluate(
            EvaluateRegressionGateParam(
                step=7,
                current_regression_score=0.63,
                current_effective_questions=8,
                gate_policy=pol,
                ledger=_make_ledger((*healthy, 0.65)),
            ),
        )
        self.assertFalse(r2.should_halt)
        self.assertEqual(r2.regression_breach_streak, 2)
        self.assertEqual(r2.dynamic_threshold, frozen_lcl)

        r3 = strategy.evaluate(
            EvaluateRegressionGateParam(
                step=8,
                current_regression_score=0.62,
                current_effective_questions=8,
                gate_policy=pol,
                ledger=_make_ledger((*healthy, 0.65, 0.63)),
            ),
        )
        self.assertTrue(r3.should_halt)
        self.assertEqual(r3.regression_breach_streak, 3)
        self.assertEqual(r3.dynamic_threshold, frozen_lcl)

    def test_absolute_min_score_halts_immediately_even_in_warmup(self) -> None:
        """验证单步跌穿绝对最低合格线时不受 warmup 与 patience 豁免，立即触发熔断。"""
        for strategy, code in (
            (GaussianLcbPatienceGateStrategy(), RegressionGateStrategyCode.GAUSSIAN_LCB_PATIENCE),
            (EmaFrozenPatienceGateStrategy(), RegressionGateStrategyCode.EMA_FROZEN_PATIENCE),
        ):
            res = strategy.evaluate(
                EvaluateRegressionGateParam(
                    step=2,
                    current_regression_score=0.12,
                    current_effective_questions=8,
                    gate_policy=_make_policy(code, warmup=3, patience=3, min_score=0.20),
                    ledger=ExperimentLedgerEntity(),
                ),
            )
            self.assertTrue(res.should_halt)
            self.assertIn("绝对最低合格线", res.halt_reason or "")

    def test_legacy_experiment_json_deserialization_and_v003_skeleton(self) -> None:
        """验证旧版 experiment.json 缺省回退至 legacy_max_drop 且 v0.0.3 骨架路径真实就绪。"""
        now_iso = datetime.now(timezone.utc).isoformat()
        legacy_raw = {
            "schema_version": 1,
            "experiment_id": "exp-v0_0_2-legacy",
            "avatar_id": 1,
            "dataset_id": "common_dataset",
            "state_machine_version": "0.0.x",
            "skill_version": "v0.0.2",
            "status": "RUNNING",
            "warmup_end_step": 1,
            "max_step": 12,
            "current_step": 9,
            "active_generation_id": "v0008",
            "failure_reason": None,
            "gate_policy": {
                "actor_shard_size": 8,
                "judge_shard_size": 5,
                "regression_sample_size": 8,
                "min_effective_questions": 3,
                "min_regression_questions": 3,
                "regression_drop_warmup_steps": 2,
                "forward_pass_score": 0.10,
                "max_forward_fail_streak": 3,
                "regression_min_score": 0.20,
                "regression_max_drop": 0.15,
                "general_window_cap": 60,
            },
            "revision": 10,
            "created_at": now_iso,
            "updated_at": now_iso,
        }
        restored = LocalExperimentStateRepository._deserialize_experiment(legacy_raw)
        self.assertEqual(
            restored.gate_policy.regression_gate_strategy,
            RegressionGateStrategyCode.LEGACY_MAX_DROP,
        )
        self.assertEqual(restored.gate_policy.regression_patience, 1)

        default_spec = GatePolicySpec()
        self.assertEqual(
            default_spec.regression_gate_strategy,
            RegressionGateStrategyCode.GAUSSIAN_LCB_PATIENCE,
        )
        self.assertEqual(default_spec.regression_drop_warmup_steps, 3)
        self.assertEqual(default_spec.regression_patience, 3)

        workspace_root = Path(__file__).resolve().parents[6]
        snapshot_repo = LocalGenerationSnapshotRepository(
            training_root=workspace_root / "training",
            skill_root=workspace_root / "agent" / "training" / "skill",
        )
        skeleton_dir = Path(snapshot_repo.skeleton_skill_dir("v0.0.3"))
        self.assertTrue(skeleton_dir.is_dir(), f"v0.0.3 骨架目录不存在: {skeleton_dir}")
        self.assertTrue((skeleton_dir / "SKILL.md").is_file())
        self.assertTrue((skeleton_dir / "references" / "market-regime-timeline.md").is_file())


if __name__ == "__main__":
    unittest.main()
