"""按冻结清单再整理超长原字幕，记录一次组合重试及 Windows CPU 采样。"""
import argparse
import csv
import ctypes
import hashlib
import math
import os
import re
import subprocess
import sys
import threading
import time
import tomllib
from bisect import bisect_left, bisect_right
from concurrent.futures import ProcessPoolExecutor, as_completed
from difflib import SequenceMatcher
from itertools import groupby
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
    """提取用于原文覆盖率和相似度对照的字母数字。"""
    return ''.join(c for c in text.casefold() if c.isalnum())


ENGLISH_SPAN = re.compile(r"""[A-Za-z][A-Za-z \t.,:;!?'"()/’“”–—\-]*""")


def equivalent_chars(text: str, english_char_weight: float = 4) -> float:
    """按英文段折算单条字幕的等效字数，保留小数。

    :param text: 字幕正文，不含序号和时间码。
    :param english_char_weight: 折算为一个字的英文字符数。
    :returns: 中文等非英文字母及数字计全重，英文段含内部空格和标点。
    """
    if not math.isfinite(english_char_weight) or english_char_weight <= 0:
        raise ValueError('英文折算除数必须为有限正数')
    full = sum(ch.isalnum() and not (ch.isascii() and ch.isalpha()) for ch in text)
    english = sum(len(m.group().rstrip(' \t')) for m in ENGLISH_SPAN.finditer(text))
    return full + english / english_char_weight


def read_rows(path, duration):
    """校验并读取原字幕正文和时间边界。"""
    spans = read_part_cues(path, duration)
    blocks = re.split(r'\n\s*\n', path.read_text(encoding='utf-8-sig').strip())
    return [[a, b, block.split('\n', 2)[2]] for (a, b), block in zip(spans, blocks, strict=True)]


def attempt(model, audio, original, threshold, window_ms=180_000, english_char_weight=4):
    """转写一个连续区间，验收时间与字数，并记录新旧文字差异。"""
    started = time.perf_counter()
    left, right = original[0][0], original[-1][1]
    result = dict(started_at=now(), window_ms=[left, right])
    inference_seconds = 0.0
    cuts = []
    try:
        rows = []
        for start in range(left, right, window_ms):
            end = min(start + window_ms, right)
            cuts.append([start, end])
            before_inference = time.perf_counter()
            segments = model.transcribe_chunk(audio, start/1000, end/1000)
            inference_seconds += time.perf_counter() - before_inference
            rows.extend([round(s.start*1000), round(s.end*1000), s.text] for s in segments)
        counts = [equivalent_chars(s[2], english_char_weight) for s in rows]
        old = letters(''.join(s[2] for s in original))
        new = letters(''.join(s[2] for s in rows))
        # 长窗口会放大逐字比较的开销，保留字数比例并使用长文本匹配启发式。
        score = SequenceMatcher(None, old, new, autojunk=len(old) > 1000).ratio()
        ratio = len(new)/len(old)
        state = 'accepted'
        if not rows:
            state = 'empty'
        elif any(a < left or b > right or a >= b for a,b,_ in rows) or any(a[1] > b[0] for a,b in zip(rows, rows[1:])):
            state = 'invalid_timeline'
        elif max(counts) > threshold:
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
    result.update(cuts=cuts, inference_seconds=inference_seconds)
    result.update(seconds=time.perf_counter()-started, finished_at=now())
    return result


def merge_ranges(ranges):
    """合并重叠的原字幕索引范围。"""
    merged = []
    for left, right in sorted(ranges):
        if merged and left < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], right))
        else:
            merged.append((left, right))
    return merged


def process_windows(rows, model, audio, threshold, audio_end, report, english_char_weight=4):
    """按连续命中项切窗，局部重试后回填完整原字幕范围。"""
    scan_started = time.perf_counter()
    counts = [equivalent_chars(row[2], english_char_weight) for row in rows]
    starts, ends = zip(*[row[:2] for row in rows])
    usable = len(rows) if audio_end is None else bisect_right(ends, audio_end)
    runs = [list(group) for key, group in groupby(range(usable), lambda i: counts[i] > threshold) if key]
    report.update(target_count=sum(count > threshold for count in counts), merged_run_count=len(runs),
                  scan_seconds=time.perf_counter()-scan_started,
                  outside_audio_cues=[i+1 for i in range(usable, len(rows)) if counts[i] > threshold])
    output = []
    suspect = []
    cursor = 0

    def transcribe(left, right, phase):
        """转写索引范围，并记录实际读取的音频窗口。"""
        result = attempt(model, audio, rows[left:right], threshold, english_char_weight=english_char_weight)
        report['results'].append(dict(cue=left+1, original_range=[left+1, right],
                                      old_count=sum(counts[left:right]), phase=phase,
                                      attempts=[result], state=result['state']))
        return result

    for run in runs:
        left = run[0]
        output.extend(rows[cursor:left])
        while left <= run[-1]:
            right = min(run[-1]+1, bisect_right(ends, starts[left]+180_000))
            right = max(left+1, right)
            result = transcribe(left, right, 'initial')
            if result['state'] in ('accepted', 'length_limit'):
                output.extend(result['segments'])
                suspect.extend((a, b) for (a, b, _), count in zip(result['segments'], result['counts'])
                               if count > threshold)
            else:
                output.extend(rows[left:right])
            left = right
        cursor = left
    output.extend(rows[cursor:])

    def covering(a, b):
        """返回一个时间范围覆盖的原字幕索引。"""
        left = min(bisect_right(ends, a), usable-1)
        return left, max(left+1, min(usable, bisect_left(starts, b)))

    def closed_range(left, right):
        """扩展边界，直到没有候选字幕跨过边界。"""
        while True:
            a, b = starts[left], ends[right-1]
            crossing = [(x, y) for x, y, _ in output if x < a < y or x < b < y]
            if not crossing:
                return left, right
            expanded = covering(min(a, *(x for x, _ in crossing)), max(b, *(y for _, y in crossing)))
            if expanded == (left, right):
                # 候选只跨入了原字幕间隙，也需要包含相邻原字幕。
                expanded = (left - any(x < a for x, _ in crossing),
                            right + any(y > b for _, y in crossing))
            left, right = expanded

    def replace(left, right, segments):
        """替换已闭合的范围并保留其外侧字幕。"""
        a, b = starts[left], ends[right-1]
        output[:] = ([row for row in output if row[1] <= a] + segments
                     + [row for row in output if row[0] >= b])

    retries = []
    for a, b in suspect:
        left, right = covering(a, b)
        retries.append(closed_range(max(0, left-1), min(usable, right+1)))
    accepted = []
    for left, right in merge_ranges(retries):
        result = transcribe(left, right, 'retry')
        if result['state'] == 'accepted':
            replace(left, right, result['segments'])
            accepted.append((starts[left], ends[right-1]))
    fallback = [closed_range(*covering(a, b)) for a, b in suspect
                if not any(start <= a and b <= end for start, end in accepted)]
    report['retained_original_ranges'] = [[left+1, right] for left, right in merge_ranges(fallback)]
    for left, right in merge_ranges(fallback):
        replace(left, right, rows[left:right])
    return output


def process(item, batch, settings, threshold, english_char_weight=4):
    """处理一份原稿，正式原稿仅做版本核验。"""
    started = time.perf_counter()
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
        audio_end = item.get('legacy_audio_end_ms')
        if audio_end is None and item.get('last_cue_end') == item['duration']:
            # 已登记尾条有历史越界时，仅处理落在实际音轨内的旧区间。
            audio_seconds = float(subprocess.check_output([
                'ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                '-of', 'default=nw=1:nk=1', item['audio']], text=True))
            if item['last_cue_end'] > audio_seconds + 1:
                audio_end = round(audio_seconds * 1000)
        model = IntervalTranscriber(Path(settings['model']).expanduser(), settings['cpu_threads'],
                                    Path('prompt/shi_shi_jiu_cai/transcription/glossary.txt'))
        report = dict(item, started_at=now(), pid=os.getpid(), results=[])
        if audio_end is not None:
            report['legacy_audio_end_ms'] = audio_end
        report.update(english_char_weight=english_char_weight, max_chars=threshold)
        output = process_windows(rows, model, Path(item['audio']), threshold, audio_end, report, english_char_weight)
        attempts = [entry['attempts'][0] for entry in report['results']]
        cuts = [cut for result in attempts for cut in result['cuts']]
        report.update(window_count=len(cuts), audio_seconds=sum(b-a for a,b in cuts)/1000,
                      retry_count=sum(entry['phase']=='retry' for entry in report['results']),
                      inference_seconds=sum(result['inference_seconds'] for result in attempts),
                      elapsed_seconds=time.perf_counter()-started)
        assert all(a[1] <= b[0] for a,b in zip(output, output[1:]))
        candidate = Path('.tmp')/Path(batch).name/f"{item['bvid']}-{item['cid']}"/'candidate.srt'
        atomic(candidate, ''.join(f'{i}\n{stamp(a/1000)} --> {stamp(b/1000)}\n{text}\n\n'
                                 for i,(a,b,text) in enumerate(output,1)).encode('utf-8'))
        assert read_rows(candidate, item['duration']) == output
        assert raw.read_bytes() == raw_bytes
        report.update(finished_at=now(), candidate=candidate.as_posix(),
                      remaining_count=sum(equivalent_chars(r[2], english_char_weight) > threshold for r in output),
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
    weight = plan.get('english_char_weight', 4)
    if not math.isfinite(weight) or weight <= 0:
        parser.error('english_char_weight 必须为有限正数')
    settings = tomllib.loads(Path('core/config.toml').read_text(encoding='utf-8'))['asr']
    metrics = args.batch/'metrics.json'
    report = read_json(metrics) if metrics.is_file() else dict(started_at=now(), settings=settings,
                                                                max_chars=plan['max_chars'], tasks=[], errors=[])
    if report['tasks'] and (report.get('english_char_weight') != weight or report['max_chars'] != plan['max_chars']):
        parser.error('已有结果的计数规则不同，请使用新批次目录')
    report.update(english_char_weight=weight, max_chars=plan['max_chars'])
    completed = {(item['bvid'], str(item['cid'])) for item in report['tasks']}
    pending = [item for item in plan['tasks'] if (item['bvid'], str(item['cid'])) not in completed]
    report.pop('finished_at', None)
    stop = threading.Event()
    monitor = threading.Thread(target=cpu_sample, args=(stop,args.batch/'cpu-usage.csv'))
    monitor.start()
    try:
        with ProcessPoolExecutor(max_workers=settings['processes']) as pool:
            futures = {pool.submit(process,item,str(args.batch),settings,plan['max_chars'],weight):item for item in pending}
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
