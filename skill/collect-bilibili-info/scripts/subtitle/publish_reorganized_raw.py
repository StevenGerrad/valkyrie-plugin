"""将原稿再整理的已验收候选稿归档到正式路径，并备份历史原稿。"""
import argparse
import hashlib
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from core.file import atomic, now, read_json, save
from ingestion.bilibili.subtitle import read_part_cues
from ingestion.storage.impl.local_file.workspace import write_lock


def beyond_audio(path: Path, end_ms: int) -> list[tuple[int, int, str]]:
    """读取触及音频末端以外的原字幕，忽略重新编号。"""
    spans = read_part_cues(path)
    blocks = re.split(r'\n\s*\n', path.read_text(encoding='utf-8-sig').strip())
    return [(start, end, block.split('\n', 2)[2])
            for (start, end), block in zip(spans, blocks, strict=True) if end > end_ms]


def digest(content: bytes) -> str:
    """计算文件内容摘要。"""
    return hashlib.sha256(content).hexdigest()


def tasks_for_batches(batches: list[Path]) -> list[dict]:
    """按输入顺序取同一原稿最近一次已完成的候选稿。"""
    tasks = {}
    for batch in batches:
        name = 'pilot-metrics.json' if (batch/'pilot-metrics.json').is_file() else 'metrics.json'
        metrics = read_json(batch/name)
        if 'finished_at' not in metrics:
            raise ValueError(f'批次尚未完成：{batch}')
        for task in metrics['tasks']:
            raw = Path(task.get('raw') or task['source'])
            tasks[raw] = dict(task, batch=str(batch))
    return list(tasks.values())


def publish(task: dict, channel: Path, temporary: Path, index_path: Path) -> dict:
    """持锁核对版本、备份旧稿、更新正式稿与资料索引并读回。"""
    raw = Path(task.get('raw') or task['source'])
    candidate = Path(task['candidate'])
    new_bytes = candidate.read_bytes()
    new_sha = digest(new_bytes)
    read_part_cues(candidate, task.get('duration') or task.get('audio_seconds'))
    relative = raw.relative_to(channel).as_posix()
    part = temporary / f"{task['bvid']}-{task['cid']}"
    backup = part / f"raw.before-{task['source_sha256']}.srt"
    staged = part / 'candidate.srt'
    with write_lock():
        index = read_json(index_path)
        matches = [(key, row) for key, row in index['records'].items()
                   if row.get('raw_file') == relative and row.get('source_key') == task['bvid']
                   and str(row.get('cid')) == str(task['cid'])]
        if len(matches) != 1:
            raise ValueError('正式索引未唯一定位原稿')
        key, row = matches[0]
        current_bytes = raw.read_bytes()
        current_sha = digest(current_bytes)
        indexed_sha = row.get('content_hash')
        if (audio_end := task.get('legacy_audio_end_ms')) is not None:
            reference = backup if backup.is_file() else raw
            if beyond_audio(candidate, audio_end) != beyond_audio(reference, audio_end):
                raise ValueError('历史越界字幕正文或时间码发生变化')
        if current_sha == new_sha:
            if indexed_sha not in (None, current_sha, task['source_sha256']):
                raise ValueError('索引摘要与已更新原稿冲突')
            if indexed_sha != new_sha:
                row.update(content_hash=new_sha, updated_at=now())
                save(index_path, index)
            return dict(rank=task['rank'], material_id=key, status='already_current', raw=str(raw),
                        raw_sha256=new_sha, backup=str(backup) if backup.is_file() else None)
        if current_sha != task['source_sha256'] or indexed_sha not in (None, current_sha, new_sha):
            raise ValueError('正式原稿或索引版本已变化')
        if backup.is_file():
            if digest(backup.read_bytes()) != current_sha:
                raise ValueError('已有历史备份与正式原稿版本不一致')
        else:
            atomic(backup, current_bytes)
        atomic(staged, new_bytes)
        if digest(staged.read_bytes()) != new_sha:
            raise ValueError('暂存新稿读回不一致')
        atomic(raw, new_bytes)
        row.update(content_hash=new_sha, updated_at=now())
        save(index_path, index)
        if digest(raw.read_bytes()) != new_sha or read_json(index_path)['records'][key]['content_hash'] != new_sha:
            raise ValueError('正式原稿或索引读回不一致')
        read_part_cues(raw, task.get('duration') or task.get('audio_seconds'))
        return dict(rank=task['rank'], material_id=key, status='published', raw=str(raw),
                    raw_sha256=new_sha, previous_sha256=current_sha, backup=str(backup))


def main() -> None:
    """按批次候选稿逐份提交，可从已保存的结果继续运行。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('batches', nargs='+', type=Path)
    parser.add_argument('--avatar-slug', default='shi_shi_jiu_cai')
    parser.add_argument('--publication-id', required=True)
    args = parser.parse_args()
    channel = Path('data')/args.avatar_slug/'bilibili'
    temporary = Path('.tmp')/args.publication_id
    report_path = Path('logs/vibe-coding')/args.publication_id/'results.json'
    report = read_json(report_path) if report_path.is_file() else dict(started_at=now(), completed=[], errors=[])
    completed = {item['raw'] for item in report['completed']}
    for task in tasks_for_batches(args.batches):
        raw = str(Path(task.get('raw') or task['source']))
        if raw in completed:
            continue
        try:
            item = publish(task, channel, temporary, channel/'material.json')
            report['completed'].append(item)
            completed.add(raw)
        except Exception as exc:
            report['errors'].append(dict(rank=task['rank'], raw=raw, error=f'{type(exc).__name__}: {exc}'))
        save(report_path, report)
    report['finished_at'] = now()
    save(report_path, report)
    print(f"已提交或复用 {len(report['completed'])} 份，错误 {len(report['errors'])} 份")


if __name__ == '__main__':
    main()
