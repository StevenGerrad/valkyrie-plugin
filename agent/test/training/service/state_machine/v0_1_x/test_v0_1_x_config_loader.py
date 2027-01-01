"""验证 `v0.1.x` 外置 JSONC 默认业务配置、两级合并优先级、模型全称快照与零代码兜底强报错机制。"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from agent.common.errors import ConfigurationError
from agent.training.service.state_machine.v0_1_x.config import (
    get_default_experiment_config_detail,
    load_raw_default_experiment_config,
    resolve_v01_experiment_config,
)
from core.file import read_jsonc, strip_jsonc_comments
from integration.subagent.config_loader import (
    SubagentConfigurationError,
    load_subagent_config,
)
from integration.subagent.models import resolve_model_selection


class TestV01xConfigDecoupling(unittest.TestCase):
    """验证 JSONC 注释解析、默认配置真源、实验配置优先级与零代码兜底报错红线。"""

    def test_jsonc_strips_comments_without_touching_urls_in_strings(self) -> None:
        raw = """{
            // 单行注释：URL 不应被误删
            "url": "https://api.deepseek.com/v1",
            /* 块注释
               跨多行 */
            "count": 5
        }"""
        parsed = json.loads(strip_jsonc_comments(raw))
        self.assertEqual(parsed["url"], "https://api.deepseek.com/v1")
        self.assertEqual(parsed["count"], 5)

        with self.assertRaises(ValueError):
            strip_jsonc_comments('{"a": 1 /* 未闭合注释')

    def test_default_jsonc_config_loads_v012_models_strategies_and_shard8(self) -> None:
        detail = get_default_experiment_config_detail()
        self.assertEqual(detail.state_machine_version, "0.1.x")
        self.assertEqual(detail.skill_version, "v0.1.2")
        self.assertEqual(detail.core_policy.actor_shard_size, 8)
        self.assertEqual(detail.core_policy.judge_shard_size, 8)
        self.assertEqual(
            detail.v01_policy.eval_model_profiles,
            [
                "deepseek_v4_1_1214_flash_thinking",
                "gemini_4_helium_medium_host",
                "codex_gpt_6_1_sol_low",
            ],
        )
        self.assertEqual(
            detail.v01_policy.judge_execution_strategy.value,
            "cross_family_single_judge",
        )
        self.assertEqual(
            detail.v01_policy.judge_model_profiles,
            ["deepseek_v4_pro_nothink", "gemini_4_helium_medium_host"],
        )
        self.assertTrue(detail.v01_policy.symmetric_arb_judge_on_same_family)
        self.assertEqual(
            detail.v01_policy.candidate_evolution_strategy.value,
            "multi_extractor_single_architect",
        )
        self.assertEqual(
            detail.v01_policy.extractor_model_profiles,
            ["deepseek_v4_pro_nothink", "gemini_4_helium_medium_host"],
        )
        self.assertEqual(detail.v01_policy.trainer_model_profile, "gemini_4_helium_high_host")
        self.assertEqual(
            detail.v01_policy.repairer_model_profiles,
            ["codex_gpt_6_1_sol_medium", "gemini_4_helium_medium_host"],
        )
        self.assertEqual(detail.v01_policy.consolidator_model_profile, "codex_gpt_6_1_sol_medium")
        self.assertEqual(detail.v01_policy.quota_fallback_strategy.value, "fixed_fallback")
        self.assertEqual(
            detail.v01_policy.fallback_model_profiles[0],
            "deepseek_v4_pro_nothink",
        )
        self.assertEqual(detail.v01_policy.consolidation_verify_sample_size, 8)
        self.assertEqual(detail.v01_policy.timeline_window_chars_warning, 900)

        # 确认全称模型快照已展开且包含底层真实版本
        self.assertEqual(
            detail.resolved_model_snapshots["deepseek_v4_1_1214_flash_thinking"]["canonical_model_name"],
            "DeepSeek-V4.1-1214-Flash (Thinking)",
        )
        self.assertEqual(
            detail.resolved_model_snapshots["deepseek_v4_pro_nothink"]["canonical_model_name"],
            "DeepSeek-V4-Pro (No-Think, T=0.0)",
        )
        self.assertEqual(
            detail.resolved_model_snapshots["codex_gpt_6_1_sol_medium"]["canonical_model_name"],
            "GPT-6.1-Sol (effort=medium)",
        )
        self.assertEqual(
            detail.resolved_model_snapshots["gemini_4_helium_high_host"]["canonical_model_name"],
            "Gemini 4 Helium (High)",
        )
        self.assertEqual(len(detail.available_strategy_options), 10)

    def test_experiment_config_overrides_default_and_falls_back_for_incremental_fields(self) -> None:
        # 模拟实验目录中只写了增量配置，其余字段从默认 JSONC 兜底
        incremental = {
            "core_policy": {"actor_shard_size": 4},
            "v01_policy": {"sleep_interval_steps": 5},
        }
        resolved = resolve_v01_experiment_config(experiment_config_raw=incremental)
        self.assertEqual(resolved.core_policy.actor_shard_size, 4)
        self.assertEqual(resolved.core_policy.judge_shard_size, 8)  # 来自默认 JSONC
        self.assertEqual(resolved.v01_policy.sleep_interval_steps, 5)
        self.assertEqual(
            resolved.overrides_from_default,
            {
                "core_policy": {"actor_shard_size": 4},
                "v01_policy": {"sleep_interval_steps": 5},
            },
        )

    def test_fail_fast_when_default_file_missing_or_field_deleted_zero_code_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            # 1. 默认配置文件不存在 -> 必须直接报错（禁止代码兜底）
            with self.assertRaises(ConfigurationError):
                resolve_v01_experiment_config(
                    default_config_path=tmp_dir / "non_existent.jsonc",
                )

            # 2. 默认配置文件缺少任一必需字段且实验配置也未提供 -> 必须直接报错
            broken_default = load_raw_default_experiment_config()
            broken_default["core_policy"].pop("actor_shard_size")
            broken_path = tmp_dir / "broken_default.jsonc"
            broken_path.write_text(json.dumps(broken_default, ensure_ascii=False), encoding="utf-8")
            with self.assertRaises(ConfigurationError):
                resolve_v01_experiment_config(default_config_path=broken_path)

            # 但若实验配置显式补齐了该字段，则按两级合并可通过校验
            recovered = resolve_v01_experiment_config(
                experiment_config_raw={"core_policy": {"actor_shard_size": 6}},
                default_config_path=broken_path,
            )
            self.assertEqual(recovered.core_policy.actor_shard_size, 6)

            # 3. 缺写角色模型字段 -> 必须直接报错
            broken_v01 = load_raw_default_experiment_config()
            broken_v01["v01_policy"].pop("trainer_model_profile")
            broken_v01_path = tmp_dir / "broken_v01.jsonc"
            broken_v01_path.write_text(json.dumps(broken_v01, ensure_ascii=False), encoding="utf-8")
            with self.assertRaises(ConfigurationError):
                resolve_v01_experiment_config(default_config_path=broken_v01_path)

    def test_fail_fast_on_unregistered_or_retired_model_profile(self) -> None:
        with self.assertRaises(ConfigurationError):
            resolve_v01_experiment_config(
                overrides={"v01_policy": {"judge_model_profiles": ["deepseek_chat_judge_t0"]}},
            )
        with self.assertRaises(ConfigurationError):
            resolve_v01_experiment_config(
                overrides={"v01_policy": {"consolidator_model_profile": "codex_astra_high"}},
            )

    def test_subagent_model_profiles_fail_fast_and_host_channel_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SubagentConfigurationError):
                load_subagent_config(Path(tmp) / "missing_profiles.jsonc")

        # Antigravity 宿主档案严禁传入外部 valkyrie-subagent 执行器
        with self.assertRaises(SubagentConfigurationError):
            resolve_model_selection(profile="gemini_4_helium_medium_host")

        # 确认真实 model_profiles.jsonc 能经 read_jsonc 干净读取且无 6.2/6.3 旗舰
        catalog = load_subagent_config()
        self.assertNotIn("gpt-6.2-sol", catalog.codex_registered_models)
        self.assertNotIn("gpt-6.3-astra", catalog.codex_registered_models)
        self.assertIn("gpt-6.1-terra", catalog.codex_registered_models)
        self.assertIn("gpt-6.1-sol", catalog.codex_registered_models)


if __name__ == "__main__":
    unittest.main()
