"""按本地任务的阶段规则查询和推进批次。"""
import argparse
import json
from collections import Counter
from pathlib import Path

from core.execution.batch import history, manifest, record, task_data


def main() -> None:
    """读取任务、查看摘要、增量取事件或登记一次有前置版本的转换。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("summary")
    commands.add_parser("events").add_argument("--since", type=int, default=0)
    commands.add_parser("task").add_argument("id")
    event = commands.add_parser("event")
    event.add_argument("id")
    event.add_argument("previous", type=int)
    event.add_argument("kind")
    event.add_argument("--detail-file", type=Path)
    args = parser.parse_args()
    if args.command == "event":
        detail = json.loads(args.detail_file.read_text(encoding="utf-8-sig")) if args.detail_file else {}
        if not isinstance(detail, dict):
            parser.error("事件详情须为 JSON 对象")
        if args.id != "@batch":
            if args.kind not in {"dispatched", "failed", "retry"}:
                parser.error("阶段成功事件由执行脚本写入")
            prior = history(args.batch, task=args.id)
            state = prior[-1]["kind"] if prior else "planned"
            if any(e["detail"].get("workflow") == "two_pass" for e in prior):
                parser.error("两遍加工由 proof.py 管理返修和接手；正式稿获准重做时另开批次")
            if args.kind == "dispatched" and state not in {"raw_ready", "retry"}:
                parser.error("原稿尚未就绪或任务已经被领取")
            if state == "verified":
                verified = prior[-1]["detail"]
                if (args.kind != "retry" or detail.get("stage") != "proof" or not detail.get("reason")
                        or verified.get("reused") is not False or not detail.get("replace_sha256")
                        or detail["replace_sha256"] != verified.get("processed_sha256")):
                    parser.error("重开本批新稿须记录返工原因及最后验收的加工稿摘要")
        result = record(args.batch, args.id, args.previous, args.kind, detail)
    elif args.command == "events":
        result = history(args.batch, args.since)
    elif args.command == "task":
        result = dict(input=task_data(args.batch, args.id),
                      events=history(args.batch, task=args.id))
    else:
        states = {t["id"]: "planned" for t in manifest(args.batch)["tasks"]}
        events = history(args.batch)
        for event in events:
            if event["task"] != "@batch":
                states[event["task"]] = event["kind"]
        result = dict(counts=Counter(states.values()), cursor=events[-1]["seq"] if events else 0)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()

