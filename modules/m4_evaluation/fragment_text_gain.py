"""
fragment_text_gain.py — 예비 측정: 조각에서 본문 글자를 고르면 얼마나 맞게 고르는가 (M4)

원본만 가지고 계산한다 (피해 문서를 만들지 않는다). resync_gain.py 와 같은 방법으로 조각을 만들고,
m3_recovery/fragment_picker.py 로 본문 글자를 고른 뒤 원본과 대조한다.

    지금          지금 방식으로 건지는 본문 (정상 엔트리 전체 + 부분손상 엔트리의 앞부분)
    조각 안 본문  조각에서 글자 전체의 값이 나온 것 가운데 원본의 <hp:t> 안에 있는 글자 (고르기의 상한)
    맞게 고름     고른 글자 가운데 실제 본문(<hp:t> 안)인 것
    잘못 고름     고른 글자 가운데 본문이 아닌 것 (태그 부스러기나 다른 요소의 글자)
    놓침          조각 안 본문 가운데 고르지 못한 것
    틀린 글자     고른 바이트가 원본과 다른 것 (0 이어야 한다)
    글자 수 기준이다 (한글 한 글자 = 1). 이미 얻은 앞부분과 겹치는 부분은 세지 않는다.

출력: results/evaluation/fragment_text_gain.csv (문서별), 화면에 실행별 요약

실행:  python modules/m4_evaluation/fragment_text_gain.py                    모든 실행 (기본)
       python modules/m4_evaluation/fragment_text_gain.py --runs medusa_v4,akira
       python modules/m4_evaluation/fragment_text_gain.py --show 20          잘못 고른 것·놓친 것의 예를 20개씩 보여 준다
       python modules/m4_evaluation/fragment_text_gain.py --join-hole 12 --join-ascii 6     기준값을 바꿔 본다
"""
import csv
import struct
import sys
import time
import zipfile
from pathlib import Path
from xml.parsers import expat

ROOT = Path(__file__).resolve().parents[2]
for folder in ("common", "m1_simulator", "m2_detector", "m3_recovery", "m4_evaluation"):
    sys.path.insert(0, str(ROOT / "modules" / folder))
sys.path.insert(0, str(ROOT / "modules"))
from hwpx_core import inflate_prefix, interval_for                        # noqa: E402
from detector import classify, safe_length, NORMAL, PARTIAL              # noqa: E402
from extractor import SECTION                                           # noqa: E402
from deflate_resync import continue_block, resync, walk_blocks          # noqa: E402
from fragment_picker import pick, known_parts, JOIN_HOLE, JOIN_ASCII        # noqa: E402
from resync_gain import ranges_for, plain_runs, SCAN_LIMIT               # noqa: E402
import simulator                                                        # noqa: E402

ORIGINALS = ROOT / "dataset" / "originals"
LEAD = bytes(0 if 0x80 <= b < 0xC0 else 1 for b in range(256))            # 글자의 첫 바이트면 1


def text_mask(xml):
    """xml 과 같은 길이의 바이트열. <hp:t> 안의 글자에 해당하는 바이트 자리가 1 (&amp; 같은 표기는 전체가 1)"""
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
            begin = parser.CurrentByteIndex
            size = len(text.encode("utf-8"))
            if xml[begin:begin + 1] == b"&" and len(text) == 1:
                size = xml.index(b";", begin) - begin + 1
            mask[begin:begin + size] = b"\x01" * size

    parser.StartElementHandler, parser.EndElementHandler, parser.CharacterDataHandler = start, end, chars
    parser.Parse(xml, True)
    return bytes(mask)


def both(a, b):
    """같은 길이의 0/1 바이트열 둘 → 둘 다 1 인 자리만 1"""
    return (int.from_bytes(a, "big") & int.from_bytes(b, "big")).to_bytes(len(a), "big")


def measure(path, family, pattern, params, options, examples):
    raw = path.read_bytes()
    ranges = ranges_for(len(raw), family, pattern, params)
    row = {"file": path.name, "size": len(raw), "interval": interval_for(len(raw)) if family == "medusa" else "",
           "text_chars": 0, "now": 0, "fragments": 0, "in_fragments": 0, "picked_text": 0, "picked_other": 0,
           "missed": 0, "wrong_bytes": 0, "sure": 0, "has_letters": 0, "between": 0}
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            if not SECTION.match(info.filename) or info.compress_type != zipfile.ZIP_DEFLATED:
                continue
            xml = archive.read(info)
            body = both(text_mask(xml), xml.translate(LEAD))          # 본문 글자의 첫 바이트 자리만 1
            first = xml.translate(LEAD)
            name_len, extra_len = struct.unpack_from("<HH", raw, info.header_offset + 26)
            start = info.header_offset + 30 + name_len + extra_len
            end = start + info.compress_size
            entry = {"header_offset": info.header_offset, "data_offset": start,
                     "compressed_size": info.compress_size, "has_descriptor": False}
            state = classify(entry, ranges)
            row["text_chars"] += body.count(1)
            if state == NORMAL:
                row["now"] += body.count(1)
                continue
            positions = {}
            list(walk_blocks(raw[start:end], positions))
            have, prefix = 0, b""
            if state == PARTIAL:
                prefix = raw[start:start + safe_length(entry, ranges)]
                have = len(inflate_prefix(prefix)[0])
                row["now"] += body[:have].count(1)
            for a, b in plain_runs(start, end, ranges):
                if a == start and state == PARTIAL:
                    continue
                found = continue_block(prefix, raw[a:b], at_stream_end=(b == end)) if prefix else None
                if found is None:
                    found = resync(raw[a:b], at_stream_end=(b == end), scan_limit=SCAN_LIMIT)
                if found is None:
                    continue
                piece = found["data"]
                offset = positions.get((a - start) * 8 + found["start_bit"])
                if offset is None or offset + len(piece) > len(xml):
                    row["wrong_bytes"] += len(piece) - piece.count(0xFF)
                    continue
                row["fragments"] += 1
                floor = max(offset, have)                                # 이미 얻은 앞부분과 겹치는 곳은 세지 않는다
                window = body[offset:offset + len(piece)]
                available = bytearray(len(piece))                        # 조각 안 본문: 글자 전체의 값이 나온 것만
                for pos, data in known_parts(piece):
                    available[pos:pos + len(data)] = window[pos:pos + len(data)]
                if floor > offset:
                    available[:floor - offset] = bytes(floor - offset)
                row["in_fragments"] += available.count(1)
                taken = bytearray(len(piece))
                for part in pick(piece, options["join_hole"], options["join_ascii"]):
                    pos, data = part["pos"], part["data"]
                    truth = xml[offset + pos:offset + pos + len(data)]
                    if truth != data:
                        row["wrong_bytes"] += sum(1 for x, y in zip(data, truth) if x != y)
                        continue
                    if offset + pos + len(data) <= floor:
                        continue
                    begin = max(pos, floor - offset)
                    taken[begin:pos + len(data)] = b"\x01" * (pos + len(data) - begin)
                    hit = available[begin:pos + len(data)].count(1)
                    chars = first[offset + begin:offset + pos + len(data)].count(1)
                    row["picked_text"] += hit
                    row["picked_other"] += chars - hit
                    row[{"확실": "sure", "글자 있음": "has_letters", "사이": "between"}[part["why"]]] += chars
                    if chars - hit and len(examples["other"]) < options["show"]:
                        examples["other"].append((part["why"], xml[max(0, offset + pos - 40):offset + pos].decode("utf-8", "replace"),
                                                  data.decode("utf-8"), path.name))
                lost = both(bytes(available), bytes(1 - t for t in taken))
                row["missed"] += lost.count(1)
                cursor = lost.find(1)
                while cursor != -1 and len(examples["missed"]) < options["show"]:
                    stop = cursor
                    while stop < len(piece) and piece[stop] != 0xFF and stop - cursor < 60:
                        stop += 1
                    examples["missed"].append((piece[max(0, cursor - 20):cursor].replace(b"\xff", b"\xe2\x96\xa1").decode("utf-8", "replace"),
                                               piece[cursor:stop].decode("utf-8", "replace"), path.name))
                    cursor = lost.find(1, stop + 200)
    return row


def rate(part, whole):
    return part / whole if whole else None


def mean(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def pct(value):
    return "     -" if value is None else f"{value * 100:5.1f}%"


def summary_line(label, group):
    total = lambda key: sum(r[key] for r in group)                        # noqa: E731
    now = mean([rate(r["now"], r["text_chars"]) for r in group])
    after = mean([rate(r["now"] + r["picked_text"], r["text_chars"]) for r in group])
    top = mean([rate(r["now"] + r["in_fragments"], r["text_chars"]) for r in group])
    picked = total("picked_text") + total("picked_other")
    return (f"{label:<16} {len(group):>4} | 조각 {total('fragments'):>4} | {pct(now)} → {pct(after)} (상한 {pct(top)}) | "
            f"조각 안 본문 {total('in_fragments'):>8,}자 | 맞게 고름 {total('picked_text'):>8,} | 잘못 고름 {total('picked_other'):>7,} "
            f"({pct(rate(total('picked_other'), picked))}) | 놓침 {total('missed'):>7,} ({pct(rate(total('missed'), total('in_fragments')))}) | "
            f"틀린 바이트 {total('wrong_bytes'):,}")


def main():
    argv = sys.argv[1:]

    def option(name, default):
        return int(argv[argv.index(name) + 1]) if name in argv else default

    wanted = argv[argv.index("--runs") + 1].split(",") if "--runs" in argv else ["all"]
    options = {"join_hole": option("--join-hole", JOIN_HOLE), "join_ascii": option("--join-ascii", JOIN_ASCII),
               "show": option("--show", 0)}
    files = sorted(ORIGINALS.glob("*.hwpx"))
    if not files:
        print(f"원본이 없습니다: {ORIGINALS}")
        return 1
    print(f"원본 {len(files)}개. 글자 수 기준, 비율은 문서별 값의 평균. 기준값: 줄 잇기 {options['join_hole']} B, 사이 토막 {options['join_ascii']} B")
    print(f"{'실행':<16} {'문서':>4} | 본문: 지금 → 고른 뒤 (상한 = 조각 안 본문을 다 골랐을 때)")
    rows, examples, sample = [], {"other": [], "missed": []}, []
    for run_name, family, pattern, params in simulator.RUNS:
        if wanted != ["all"] and run_name not in wanted:
            continue
        started = time.perf_counter()
        group = []
        for index, path in enumerate(files, 1):
            row = {"run": run_name}
            row.update(measure(path, family, pattern, params, options, examples))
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
    total = lambda key: sum(r[key] for r in rows)                         # noqa: E731
    print(f"\n고른 글자의 근거: 태그 옆(확실) {total('sure'):,}자 / 글자 있음 {total('has_letters'):,}자 / 사이 토막 {total('between'):,}자")
    if options["show"]:
        print("\n잘못 고른 것의 예 (근거 | 원본에서 바로 앞 40바이트 | 고른 것)")
        for why, before, data, name in examples["other"]:
            print(f"  [{why}] …{before!r} | {data!r}   ({name})")
        print("\n놓친 것의 예 (조각에서 바로 앞 | 놓친 글자가 시작하는 곳)")
        for before, data, name in examples["missed"]:
            print(f"  …{before!r} | {data!r}   ({name})")
    out = ROOT / "results" / "evaluation" / "fragment_text_gain.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    print(f"→ {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
