"""按冻结清单再整理超长原字幕，记录一次组合重试及 Windows CPU 采样。"""
import argparse
import csv
import ctypes
import hashlib
import os
import re
import subprocess
import sys
import threading
import time
import tomllib
from concurrent.futures import ProcessPoolExecutor, as_completed
from difflib import SequenceMatcher
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from core.file import atomic, now, read_json, save
from ingestion.bilibili.subtitle import read_part_cues
from integration.converter.seaco import SeacoTranscriber
from integration.converter.subtitle import stamp


def report_directory(batch, item):
    """使用分 P 的身份定位报告，兼容旧批次的序号目录。"""
    return Path(batch)/str(item.get('task_id', item['rank']))


def save_report(path, value):
    """重试 Windows 上短暂占用报告文件导致的写入失败。"""
    for attempt_number in range(6):
        try:
            save(path, value)
            return
        except PermissionError:
            if attempt_number == 5:
                raise
            time.sleep(.05 * (attempt_number + 1))


class IntervalTranscriber(SeacoTranscriber):
    """使用已在十份试验中验证的五秒语音分段上限。"""

    @staticmethod
    def vad_parameters():
        """返回本批次的分段参数。"""
        return {**SeacoTranscriber.vad_parameters(), 'max_speech_duration_s': 5}


def letters(text):
    """提取用于计数和覆盖对照的字母数字。"""
    return ''.join(c for c in text.casefold() if c.isalnum())


def read_rows(path, duration):
    """校验并读取原字幕正文和时间边界。"""
    spans = read_part_cues(path, duration)
    blocks = re.split(r'\n\s*\n', path.read_text(encoding='utf-8-sig').strip())
    return [[a, b, block.split('\n', 2)[2]] for (a, b), block in zip(spans, blocks, strict=True)]


def attempt(model, audio, original, threshold):
    """转写一个连续区间，验收时间与字数，并记录新旧文字差异。"""
    started = time.perf_counter()
    left, right = original[0][0], original[-1][1]
    result = dict(started_at=now(), window_ms=[left, right])
    try:
        rows = [[round(s.start*1000), round(s.end*1000), s.text]
                for s in model.transcribe_chunk(audio, left/1000, right/1000)]
        counts = [len(letters(s[2])) for s in rows]
        old = letters(''.join(s[2] for s in original))
        new = letters(''.join(s[2] for s in rows))
        score = SequenceMatcher(None, old, new, autojunk=False).ratio()
        ratio = len(new)/len(old)
        state = 'accepted'
        if not rows:
            state = 'empty'
        elif any(a < left or b > right or a >= b for a,b,_ in rows) or any(a[1] > b[0] for a,b in zip(rows, rows[1:])):
            state = 'invalid_timeline'
        elif max(counts) >= threshold:
            state = 'length_limit'
        elif min(counts) == 0:
            state = 'empty_text'
        result.update(state=state, segments=rows, counts=counts, similarity=score, length_ratio=ratio,
                      old_count=len(old), new_count=len(new),
                      review_flags=[name for name, flagged in (
                          ('length_ratio', not .70 <= ratio <= 1.35),
                          ('similarity', score < .65)) if flagged])
    except Exception as exc:
        result.update(state='inference_error', error=f'{type(exc).__name__}: {exc}')
    result.update(seconds=time.perf_counter()-started, finished_at=now())
    return result


def process(item, batch, settings, threshold):
    """处理一份原稿，正式原稿仅做版本核验。"""
    target = report_directory(batch, item)
    target.mkdir(exist_ok=True)
    # 底层模型每段会输出术语表，将其留在批次日志中。
    with (target/'inference.log').open('a', encoding='utf-8') as log:
        os.dup2(log.fileno(), 1)
        os.dup2(log.fileno(), 2)
        raw = Path(item['raw'])
        raw_bytes = raw.read_bytes()
        assert hashlib.sha256(raw_bytes).hexdigest() == item['source_sha256']
        rows = read_rows(raw, item['duration'])
        audio_end = None
        if item.get('last_cue_end') == item['duration']:
            # 已登记尾条有历史越界时，仅处理落在实际音轨内的旧区间。
            audio_seconds = float(subprocess.check_output([
                'ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                '-of', 'default=nw=1:nk=1', item['audio']], text=True))
            if item['last_cue_end'] > audio_seconds + 1:
                audio_end = round(audio_seconds * 1000)
                item = dict(item, legacy_audio_end_ms=audio_end)
        model = IntervalTranscriber(Path(settings['model']).expanduser(), settings['cpu_threads'],
                                    Path('prompt/shi_shi_jiu_cai/transcription/glossary.txt'))
        report = dict(item, started_at=now(), pid=os.getpid(), results=[])
        replacements = {}
        covered = set()
        for i, row in enumerate(rows):
            if len(letters(row[2])) <= threshold or i in covered:
                continue
            if audio_end is not None and row[1] > audio_end:
                report['results'].append(dict(cue=i+1, old_count=len(letters(row[2])), attempts=[],
                                              state='outside_audio', original_range=[i+1,i+1]))
                continue
            first = attempt(model, Path(item['audio']), [row], threshold)
            tries = [first]
            left, right = i, i
            if first['state'] == 'length_limit':
                left, right = max(0, i-1), min(len(rows)-1, i+1)
                if audio_end is not None and rows[right][1] > audio_end:
                    right = i
                if left != right:
                    tries.append(attempt(model, Path(item['audio']), rows[left:right+1], threshold))
            final = tries[-1]
            if final['state'] == 'accepted':
                # 组合重试成功时撤销同范围内的旧候选，按原稿索引整体回填。
                overlap = [key for key, (end, _) in replacements.items() if key <= right and end >= left]
                if any(key < left or replacements[key][0] > right for key in overlap):
                    final['state'] = 'replacement_overlap'
                else:
                    for key in overlap:
                        del replacements[key]
                    replacements[left] = (right, final['segments'])
                    covered.update(range(left, right+1))
            report['results'].append(dict(cue=i+1, old_count=len(letters(row[2])), attempts=tries,
                                          state=final['state'], original_range=[left+1,right+1]))
            if len(report['results']) % 10 == 0:
                save_report(target/'report.json', report)
        output = []
        cursor = 0
        while cursor < len(rows):
            if cursor in replacements:
                end, replacement = replacements[cursor]
                output.extend(replacement)
                cursor = end+1
            else:
                output.append(rows[cursor])
                cursor += 1
        assert all(a[1] <= b[0] for a,b in zip(output, output[1:]))
        candidate = Path('.tmp')/Path(batch).name/f"{item['bvid']}-{item['cid']}"/'candidate.srt'
        atomic(candidate, ''.join(f'{i}\n{stamp(a/1000)} --> {stamp(b/1000)}\n{text}\n\n'
                                 for i,(a,b,text) in enumerate(output,1)).encode('utf-8'))
        assert read_rows(candidate, item['duration']) == output
        assert raw.read_bytes() == raw_bytes
        report.update(finished_at=now(), candidate=candidate.as_posix(),
                      target_count=sum(len(letters(r[2]))>threshold for r in rows),
                      remaining_count=sum(len(letters(r[2]))>threshold for r in output),
                      output_cues=len(output), source_unchanged=True)
        save_report(target/'report.json', report)
        return {key:value for key,value in report.items() if key != 'results'}


def cpu_sample(stop, path):
    """每五秒用系统时间差记录整机 CPU 使用率。"""
    def times():
        """读取 Windows 空闲、内核和用户累计时间。"""
        values = [ctypes.c_ulonglong() for _ in range(3)]
        if not ctypes.windll.kernel32.GetSystemTimes(*(ctypes.byref(v) for v in values)):
            raise ctypes.WinError()
        return [v.value for v in values]
    previous = times()
    with path.open('a', newline='', encoding='utf-8') as out:
        writer = csv.writer(out)
        if path.stat().st_size == 0:
            writer.writerow(['timestamp_utc', 'cpu_percent'])
        while True:
            finished = stop.wait(5)
            current = times()
            idle, kernel, user = [b-a for a,b in zip(previous,current)]
            total = kernel+user
            writer.writerow([now(), round(100*(1-idle/total),3) if total else 0])
            out.flush()
            previous = current
            if finished:
                return


def main():
    """启动冻结清单中的任务，保存批级进度及 CPU 记录。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('batch', type=Path)
    args = parser.parse_args()
    plan = read_json(args.batch/'plan.json')
    settings = tomllib.loads(Path('core/config.toml').read_text(encoding='utf-8'))['asr']
    metrics = args.batch/'metrics.json'
    report = read_json(metrics) if metrics.is_file() else dict(started_at=now(), settings=settings,
                                                                max_chars=plan['max_chars'], tasks=[], errors=[])
    completed = {(item['bvid'], str(item['cid'])) for item in report['tasks']}
    pending = [item for item in plan['tasks'] if (item['bvid'], str(item['cid'])) not in completed]
    report.pop('finished_at', None)
    stop = threading.Event()
    monitor = threading.Thread(target=cpu_sample, args=(stop,args.batch/'cpu-usage.csv'))
    monitor.start()
    try:
        with ProcessPoolExecutor(max_workers=settings['processes']) as pool:
            futures = {pool.submit(process,item,str(args.batch),settings,plan['max_chars']):item for item in pending}
            for future in as_completed(futures):
                item = futures[future]
                try:
                    value = future.result()
                    report['tasks'].append(value)
                    report['errors'] = [error for error in report['errors']
                                        if error.get('task_id', error['rank']) != item.get('task_id', item['rank'])]
                    print(f"完成 {len(report['tasks'])}/{len(plan['tasks'])}，第 {item['rank']} 期，残留 {value['remaining_count']}",flush=True)
                except Exception as exc:
                    report['errors'].append(dict(rank=item['rank'], task_id=item.get('task_id', item['rank']), error=repr(exc)))
                save_report(metrics,report)
    finally:
        stop.set()
        monitor.join()
        report['finished_at'] = now()
        review = []
        for task in report['tasks']:
            path = report_directory(args.batch, task)/'report.json'
            for result in read_json(path)['results']:
                if not result['attempts']:
                    continue
                attempt_result = result['attempts'][-1]
                if 'length_ratio' not in attempt_result:
                    continue
                review.append(dict(rank=task['rank'], bvid=task['bvid'], cid=task['cid'], cue=result['cue'],
                                   old_count=attempt_result.get('old_count', result['old_count']),
                                   new_count=attempt_result.get('new_count', sum(attempt_result['counts'])),
                                   window_ms=attempt_result['window_ms'],
                                   length_ratio=attempt_result['length_ratio'],
                                   similarity=attempt_result['similarity'],
                                   review_flags=attempt_result.get('review_flags', []),
                                   raw=task['raw'], report=path.as_posix(),
                                   candidate=task['candidate']))
        report['review_flag_count'] = sum(bool(item['review_flags']) for item in review)
        report['largest_length_ratios'] = sorted(review, key=lambda item:item['length_ratio'],
                                                 reverse=True)[:10]
        save_report(metrics,report)


if __name__ == '__main__':
    main()
