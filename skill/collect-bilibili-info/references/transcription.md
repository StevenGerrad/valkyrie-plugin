# 本地音频首次转写

在插件根目录执行 `uv sync --locked --extra bilibili --extra seaco --python 3.12` 安装项目级 CPU 转写依赖。采集脚本从当前解释器调用 `integration.converter.seaco.SeacoTranscriber`，已有字幕的登记和复用可直接通过项目 Python 完成。

使用 ModelScope 的 `iic/speech_seaco_paraformer_large_asr_nat-zh-cn-16k-common-vocab8404-pytorch` 模型目录。将完整权重与配置放入 [core/config.toml](../../../core/config.toml) 的 `[asr].model` 指定位置；已有本地副本时也可用 `--model 本地目录` 覆盖。每个分 P 按静音分块恢复，Silero VAD 标出语音区间，SeACo 识别这些区间并生成 SRT。

从任务目录取得博主 slug。读取该工作区的 `prompt/<slug>/transcription/glossary.txt`，每行一个确认的 UTF-8 正写词。术语维护时对照该博主的 `proofreading.md`，保留已确认的简称，把误写、例句和待核项留给校对。缺少术语表时按无提示模式转写。`raw_ready` 事件记录 `origin=seaco`、模型与词表摘要、词数和 FunASR 版本。已有原稿按原批次规则复用；词表更新后，新转写使用新的缓存版本。

模型选择与词表对照结果见[CPU 字幕转写实验](../../../ingestion/docs/experiment/261208_CPU字幕转写模型与博主词表对照实验.md)。

需要用 Whisper 对照时，在插件根目录执行 `uv sync --locked --extra bilibili --extra seaco --extra transcription --python 3.12`，给单项 raw 或批次队列命令加 `--whisper-model 本地模型目录`。该分支使用 CPU int8，记录模型摘要，沿用原稿校验与登记流程；博主转写词表默认用于 SeACo。
