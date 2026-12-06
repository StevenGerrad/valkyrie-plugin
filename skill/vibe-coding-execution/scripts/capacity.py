"""读取可见配置，统一换算为不含主代理的上限；不探测或占用实际席位。"""
import argparse
import json
import os
import tomllib
from pathlib import Path


def main() -> None:
    """按优先级读取明确已加载的配置层，输出来源及本次派工上限。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--layer", action="append", type=Path, help="宿主已加载的额外配置，按优先级递增")
    parser.add_argument("--host-total", type=int, help="本次宿主公开的总席位，含主代理")
    parser.add_argument("--ready", type=int, help="就绪任务数")
    args = parser.parse_args()
    home = Path(os.environ.get("CODEX_HOME") or Path.home()/".codex")
    limit = source = None
    for path in [home/"config.toml", *(args.layer or [])]:
        if not path.is_file():
            if args.layer and path in args.layer:
                raise FileNotFoundError(path)
            continue
        config = tomllib.loads(path.read_text(encoding="utf-8-sig")).get("agents", {})
        value = config.get("max_concurrent_threads_per_session", config.get("max_threads"))
        if value is not None:
            if type(value) != int or value < 1:
                raise ValueError("无效子代理配置")
            limit, source = value, str(path)
    if args.host_total is not None and args.host_total < 1 or args.ready is not None and args.ready < 0:
        parser.error("席位或任务数量无效")
    host = args.host_total - 1 if args.host_total is not None else None
    caps = [v for v in (limit, host, args.ready) if v is not None]
    print(json.dumps(dict(configured_children=limit, source=source, host_children=host,
                          planned_ceiling=min(caps) if caps else None, observed_peak=None), ensure_ascii=False))


if __name__ == "__main__":
    main()

