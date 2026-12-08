"""批量采集与单项补采共用的 SeACo 并发参数。"""
import argparse
import tomllib
from pathlib import Path


def positive_int(value: str) -> int:
    """解析命令行中的并发数。

    :param value: 参数文本。
    :returns: 正整数。
    :raises ValueError: 文本无法转换为整数。
    :raises argparse.ArgumentTypeError: 数值小于 1。
    """
    count = int(value)
    if count < 1:
        raise argparse.ArgumentTypeError("须为正整数")
    return count


def add_asr_arguments(parser: argparse.ArgumentParser, *, queue: bool = False) -> None:
    """将项目默认值用于命令行参数，允许调用方按次覆盖。

    :param parser: 当前采集入口的参数解析器。
    :param queue: 批量调度入口还需读取并发进程数。
    """
    path = Path(__file__).resolve().parents[4] / "core" / "config.toml"
    with path.open("rb") as stream:
        settings = tomllib.load(stream).get("asr", {})
    if settings.get("backend") != "seaco" or not settings.get("model"):
        parser.error("asr 配置须指定 seaco 后端和本地模型目录")
    parser.add_argument("--model", default=settings["model"], help="本地 SeACo 模型目录")
    parser.add_argument("--whisper-model", type=Path, help="显式使用本地 faster-whisper 模型目录")
    options = [("--cpu-threads", "cpu_threads", "每个 SeACo 进程的 CPU 推理线程数")]
    if queue:
        options.append(("--asr", "processes", "同时转写的最大进程数"))
    for flag, key, help_text in options:
        default = settings.get(key) if isinstance(settings, dict) else None
        if type(default) is not int or default < 1:
            parser.error(f"{path} 中的 asr.{key} 须为正整数")
        parser.add_argument(flag, type=positive_int, default=default, help=help_text + "（默认 %(default)s）")
