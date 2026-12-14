"""
resync_gain.py — 예비 측정: 압축 스트림을 중간부터 풀면(deflate 재동기화) 본문을 얼마나 더 건지는가 (M4)

원본만 가지고 계산한다 (피해 문서를 만들지 않는다). 원본의 section 엔트리에 각 패밀리의 암호화 구간을 대 보고,
암호화 구간 뒤에 평문으로 남은 압축 데이터를 common/deflate_resync.py 로 실제로 풀어 본다.
풀린 결과는 원본과 한 바이트씩 대조한다.

방법 두 가지를 차례로 시도한다.
    이어 풀기   엔트리의 앞부분이 평문이면(부분손상) 거기 있는 블록 머리(허프만 표)를 그대로 써서
                암호화 구간 뒤의 평문을 블록 중간부터 푼다 (continue_block)
    새 블록     평문 구간 안에서 새 블록이 시작하는 지점을 찾아 거기서부터 푼다 (resync).
                앞부분이 암호화된 엔트리에도 쓸 수 있지만, 한글 문서의 section 은 대부분 블록이 하나라서 드물다

용어
    지금        지금 방식으로 건지는 본문 (정상 엔트리 전체 + 부분손상 엔트리의 앞부분)
    확실        새로 풀렸고 값이 나온 본문 바이트
    구멍        풀리긴 했지만 값을 모르는 본문 바이트
                (deflate 는 앞에 나온 글자를 복사해 쓰는데, 중간부터 풀면 그 '앞'이 없다)
    본문        <hp:t> 안의 글자. 비율은 '바이트' 기준이다 (한글 한 글자 = 3바이트).
                run_all 의 본문 복원율은 글자 수 기준이고 앞에서부터 이어진 부분만 세므로 값이 조금 다르다.

재동기화가 안 되는 평문 구간이 있는 이유: 다시 풀기 시작할 수 있는 곳은 deflate '블록'이 시작하는 지점뿐이다.
평문 구간 안에 블록 시작이 하나도 없으면 그 구간은 풀 수 없다.
그래서 원본 스트림을 처음부터 따라가 블록이 실제로 어디서 시작하는지도 센다 (점검용. 복구에는 쓰지 않는다).
    시도        암호화 구간 뒤에 평문으로 남은 구간의 수
    이어 풀기   그중 앞부분의 표로 이어 푼 구간
    새 블록     그중 새 블록 시작을 찾아 푼 구간
    틀린 바이트 풀린 바이트 가운데 원본과 다른 것 (0 이어야 한다). 풀기 시작한 위치가 원본의 실제 기호 경계가
                아니면 그 조각 전체를 틀린 것으로 센다.

주의: 여기서는 원본을 보고 각 section 의 위치와 끝을 안다고 가정한다 (상한에 가까운 값).
      실제 피해 문서에서는 로컬 헤더가 암호화된 엔트리의 위치를 따로 알아내야 한다.
      '헤더가 살아 있는 엔트리에서 얻은 것'을 따로 적어 둔다. 그 값은 지금 구조로 바로 구현할 수 있는 양이다.

출력: results/evaluation/resync_gain.csv (문서별), 화면에 실행별 요약

실행:  python modules/m4_evaluation/resync_gain.py                  Medusa 만 (기본)
       python modules/m4_evaluation/resync_gain.py --runs all        모든 실행
       python modules/m4_evaluation/resync_gain.py --runs akira,royal
"""
import csv
import struct
import sys
import time
import zipfile
from pathlib import Path
from xml.parsers import expat

ROOT = Path(__file__).resolve().parents[2]
for folder in ("common", "m1_simulator", "m2_detector", "m3_recovery"):
    sys.path.insert(0, str(ROOT / "modules" / folder))
sys.path.insert(0, str(ROOT / "modules"))
from hwpx_core import encrypted_ranges, inflate_prefix, interval_for      # noqa: E402
from detector import classify, safe_length, NORMAL, PARTIAL              # noqa: E402
from extractor import SECTION                                           # noqa: E402
from deflate_resync import continue_block, resync, walk_blocks, MIN_RUN, UNKNOWN   # noqa: E402
from patterns import get_pattern                                        # noqa: E402
import simulator                                                        # noqa: E402

ORIGINALS = ROOT / "dataset" / "originals"
SCAN_LIMIT = 65536           # 평문 구간 하나에서 시작 지점을 찾아 훑는 바이트 수의 상한
HOLE = bytes([UNKNOWN])


def ranges_for(size, family, pattern, params):
    if family == "medusa":
        return encrypted_ranges(size, interval_for(size))
    return get_pattern(pattern)(size, params)


def text_mask(xml):
    """xml 과 같은 길이의 바이트열. <hp:t> 안의 글자에 해당하는 바이트 자리가 1"""
    mask = bytearray(len(xml))
    depth = [0]
    parser = expat.ParserCreate()

    def start(name, attrs):
        if depth[0]:
            depth[0] += 1
        elif name.rsplit(":", 1)[-1] == "t":
            depth[0] = 1

    def end(name):
        if depth[0]:
            depth[0] -= 1

    def chars(text):
        if depth[0]:
            begin = parser.CurrentByteIndex              # 이 글자 묶음이 시작하는 바이트 위치
            size = len(text.encode("utf-8"))             # (&amp; 같은 표기는 한 바이트로만 센다)
            mask[begin:begin + size] = b"\x01" * size

    parser.StartElementHandler, parser.EndElementHandler, parser.CharacterDataHandler = start, end, chars
    parser.Parse(xml, True)
    return bytes(mask)


def plain_runs(start, end, ranges):
    """[start, end) 에서 암호화 구간을 뺀 나머지 (평문 구간 목록)"""
    runs, cursor = [], start
    for r_start, r_end in sorted(ranges):
        if r_end <= cursor or r_start >= end:
            continue
        if r_start > cursor:
            runs.append((cursor, r_start))
        cursor = max(cursor, r_end)
    if cursor < end:
        runs.append((cursor, end))
    return runs


def known_segments(piece):
    """풀린 조각에서 값이 나온 구간 목록 [(조각 안 위치, 바이트)]"""
    segments, cursor = [], 0
    for part in piece.split(HOLE):
        if part:
            segments.append((cursor, part))
        cursor += len(part) + 1
    return segments


def measure(path, family, pattern, params):
    raw = path.read_bytes()
    ranges = ranges_for(len(raw), family, pattern, params)
    row = {"file": path.name, "size": len(raw), "interval": interval_for(len(raw)) if family == "medusa" else "",
           "text_bytes": 0, "now": 0, "sure": 0, "holes": 0, "sure_header_alive": 0,
           "sections": 0, "blocks": 0, "section_bytes": 0, "single_block_sections": 0,
           "runs_tried": 0, "runs_with_boundary": 0, "runs_continued": 0, "runs_synced": 0, "sure_continued": 0, "decoded_bytes": 0, "unknown_bytes": 0, "wrong_bytes": 0, "not_aligned": 0}
    with zipfile.ZipFile(path) as archive:
        infos = [i for i in archive.infolist() if SECTION.match(i.filename)]
        for info in infos:
            if info.compress_type != zipfile.ZIP_DEFLATED:
                continue
            xml = archive.read(info)
            mask = text_mask(xml)
            name_len, extra_len = struct.unpack_from("<HH", raw, info.header_offset + 26)
            start = info.header_offset + 30 + name_len + extra_len
            end = start + info.compress_size
            entry = {"header_offset": info.header_offset, "data_offset": start,
                     "compressed_size": info.compress_size, "has_descriptor": False}
            state = classify(entry, ranges)
            row["text_bytes"] += mask.count(1)
            positions = {}                                       # 점검용: 원본의 실제 블록·기호 경계 → 나온 바이트 수
            blocks = [(b["start"], b["kind"], b["produced"]) for b in walk_blocks(raw[start:end], positions)]
            row["sections"] += 1
            row["blocks"] += len(blocks)
            row["section_bytes"] += info.compress_size
            row["single_block_sections"] += len(blocks) <= 1
            if state == NORMAL:
                row["now"] += mask.count(1)
                continue
            have = 0                                             # 지금 방식으로 얻는 앞부분의 길이
            prefix = b""
            if state == PARTIAL:
                prefix = raw[start:start + safe_length(entry, ranges)]
                have = len(inflate_prefix(prefix)[0])
                row["now"] += mask[:have].count(1)
            for a, b in plain_runs(start, end, ranges):
                if a == start and state == PARTIAL:
                    continue                                     # 앞부분은 이미 얻었다
                row["runs_tried"] += 1
                first_bit, last_bit = (a - start) * 8, (b - start) * 8
                row["runs_with_boundary"] += b - a >= MIN_RUN and any(first_bit <= bit < last_bit for bit, _, _ in blocks)
                found = continue_block(prefix, raw[a:b], at_stream_end=(b == end)) if prefix else None
                continued = found is not None
                if found is None:
                    found = resync(raw[a:b], at_stream_end=(b == end), scan_limit=SCAN_LIMIT)
                if found is None:
                    continue
                row["runs_continued" if continued else "runs_synced"] += 1
                piece = found["data"]
                row["decoded_bytes"] += len(piece)
                row["unknown_bytes"] += piece.count(UNKNOWN)
                offset = positions.get((a - start) * 8 + found["start_bit"])     # 풀기 시작한 곳이 원본의 실제 경계인가
                segments = known_segments(piece)
                if offset is None or offset + len(piece) > len(xml):
                    row["not_aligned"] += 1
                    row["wrong_bytes"] += len(piece) - piece.count(UNKNOWN)
                    continue
                mismatch = sum(sum(1 for x, y in zip(part, xml[offset + pos:offset + pos + len(part)]) if x != y)
                               for pos, part in segments if xml[offset + pos:offset + pos + len(part)] != part)
                if mismatch:
                    row["wrong_bytes"] += mismatch
                    continue
                offset_from = max(offset, have)                  # 이미 얻은 앞부분과 겹치면 겹친 만큼은 세지 않는다
                sure = sum(mask[max(offset + pos, offset_from):offset + pos + len(part)].count(1) for pos, part in segments)
                covered = mask[offset_from:offset + len(piece)].count(1)
                row["sure"] += sure
                row["holes"] += covered - sure
                if state is not None:
                    row["sure_header_alive"] += sure
                if continued:
                    row["sure_continued"] += sure
    return row


def rate(part, whole):
    return part / whole if whole else None


def mean(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def pct(value):
    return "     -" if value is None else f"{value * 100:5.1f}%"


def summary_line(label, group):
    tried, synced = sum(r["runs_tried"] for r in group), sum(r["runs_synced"] for r in group)
    decoded, unknown = sum(r["decoded_bytes"] for r in group), sum(r["unknown_bytes"] for r in group)
    now = mean([rate(r["now"], r["text_bytes"]) for r in group])
    after = mean([rate(r["now"] + r["sure"], r["text_bytes"]) for r in group])
    alive = mean([rate(r["now"] + r["sure_header_alive"], r["text_bytes"]) for r in group])
    holes = mean([rate(r["holes"], r["text_bytes"]) for r in group])
    continued = sum(r["runs_continued"] for r in group)
    only_continue = mean([rate(r["now"] + r["sure_continued"], r["text_bytes"]) for r in group])
    return (f"{label:<16} {len(group):>4} | {tried:>5} / {continued:>5} / {synced:<5} | {pct(now)} → {pct(after)} "
            f"(이어 풀기만: {pct(only_continue)}, 헤더가 살아 있는 엔트리만: {pct(alive)}) | 구멍 {pct(holes)} | "
            f"풀린 것 중 값을 모르는 바이트 {pct(rate(unknown, decoded))} | 틀린 바이트 {sum(r['wrong_bytes'] for r in group):,}")


def main():
    argv = sys.argv[1:]
    wanted = argv[argv.index("--runs") + 1].split(",") if "--runs" in argv else ["medusa_v4"]
    files = sorted(ORIGINALS.glob("*.hwpx"))
    if not files:
        print(f"원본이 없습니다: {ORIGINALS}")
        return 1
    print(f"원본 {len(files)}개. 본문 비율은 바이트 기준, 문서별 값의 평균")
    print(f"{'실행':<16} {'문서':>4} | 평문 구간: 시도 / 이어 풀기 / 새 블록 | 본문: 지금 → 풀린 뒤 (확실한 것만)")
    rows = []
    for run_name, family, pattern, params in simulator.RUNS:
        if wanted != ["all"] and run_name not in wanted:
            continue
        started = time.perf_counter()
        group = []
        for index, path in enumerate(files, 1):
            row = {"run": run_name}
            row.update(measure(path, family, pattern, params))
            group.append(row)
            if index % 20 == 0:
                print(f"  [{run_name}] {index}/{len(files)} ({time.perf_counter() - started:.0f}초)", file=sys.stderr)
        rows += group
        print(summary_line(run_name, group))
        if family == "medusa":
            for interval in sorted({r["interval"] for r in group}):
                print(summary_line(f"  I={interval}", [r for r in group if r["interval"] == interval]))
    if not rows:
        print("해당하는 실행이 없습니다. 이름은 simulator.RUNS 를 보세요.")
        return 1
    first = [r for r in rows if r["run"] == rows[0]["run"]]
    sections, blocks = sum(r["sections"] for r in first), sum(r["blocks"] for r in first)
    print(f"\nsection 의 블록 구성 (원본 {len(first)}개, section {sections}개)")
    print(f"  블록 수 합계 {blocks:,}개, section 하나에 평균 {blocks / max(1, sections):.1f}개, "
          f"블록 하나의 압축 크기 평균 {sum(r['section_bytes'] for r in first) // max(1, blocks):,} B")
    print(f"  블록이 하나뿐인 section: {sum(r['single_block_sections'] for r in first)}개 "
          f"(이런 section 은 '새 블록' 방식을 쓸 수 없고, 앞부분이 평문일 때 '이어 풀기'만 된다)")
    out = ROOT / "results" / "evaluation" / "resync_gain.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    print(f"→ {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
