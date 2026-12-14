"""
orphan_gain.py — 예비 측정: 주인 없는 평문 구간을 훑으면 본문을 얼마나 더 건지는가 (M4)

피해 문서(dataset/sim_*)를 실제 흐름대로 판정한 뒤 m3_recovery/orphan_scan.py 로 훑고, 결과를 원본과 대조한다.
원본과 라벨은 대조할 때만 본다.

    잃은 section       로컬 헤더도 목차도 없어서 지금은 위치를 모르는 본문 section (원본 기준)
    그중 처음부터 평문 그 section 의 데이터가 처음부터 평문인 것 (헤더만 암호화됨). 통째로 건질 수 있다
    그중 새 블록 있음  그 section 의 평문으로 남은 부분 안에 deflate 블록이 새로 시작하는 곳이 있는 것. 조각으로 건질 수 있다
    처음부터           찾은 것 중 구멍 없이 '<?xml' 부터 풀린 section 수(그중 끝까지 온전한 것)와 거기서 읽은 본문 글자 수.
                       본문과 같은 방식으로 원본과 앞에서부터 대조한다. 원본과 다른 글자는 '틀린 글자'에 센다
    구간               훑은 '주인 없는 평문 구간' 수
    찾음               그중 풀리는 지점을 찾은 구간
    section 으로 봄    그중 내용으로 section 이라고 판단한 것 (이것만 쓴다)
    착각               section 으로 봤는데 실제로는 section 이 아닌 것   (0 이어야 한다)
    놓침               실제 section 인데 section 이 아니라고 본 것
    본문 / 본문 아님   section 으로 본 조각에서 고른 글자 중 <hp:t> 안의 글자 / 그 밖의 글자
    틀린 바이트        풀린 바이트가 원본과 다른 것. 풀기 시작한 곳이 실제 경계가 아니면 그 조각 전체 (0 이어야 한다)
    복원율             지금(조각 포함) → 이 방법을 더했을 때. 글자 수 기준, 문서별 값의 평균

출력: results/evaluation/orphan_gain.csv (문서별), 화면에 실행별 요약

실행:  python modules/m4_evaluation/orphan_gain.py                    모든 실행
       python modules/m4_evaluation/orphan_gain.py --runs medusa_v4
       python modules/m4_evaluation/orphan_gain.py --show 10          찾은 조각을 10개까지 보여 준다
"""
import csv
import json
import struct
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for folder in ("common", "m1_simulator", "m2_detector", "m3_recovery", "m4_evaluation"):
    sys.path.insert(0, str(ROOT / "modules" / folder))
sys.path.insert(0, str(ROOT / "modules"))
from extractor import extract, SECTION                                  # noqa: E402
from deflate_resync import walk_blocks, UNKNOWN                         # noqa: E402
from fragment_picker import pick, lines_of                              # noqa: E402
from orphan_scan import scan, orphan_runs                               # noqa: E402
from evaluate import score_fragments, section_text, common_prefix_length, ORIGINALS   # noqa: E402
import simulator                                                        # noqa: E402


def original_entries(path, raw):
    """원본의 엔트리 목록 [(이름, 헤더 위치, 데이터 시작, 데이터 끝, 압축 방식)]"""
    out = []
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            name_len, extra_len = struct.unpack_from("<HH", raw, info.header_offset + 26)
            start = info.header_offset + 30 + name_len + extra_len
            out.append((info.filename, info.header_offset, start, start + info.compress_size, info.compress_type))
    return out


def measure(victim_path, show, examples):
    label = json.loads((victim_path.parent / "labels" / f"{victim_path.stem}.json").read_text(encoding="utf-8"))
    original_path = ORIGINALS / label["original_file"]
    raw = original_path.read_bytes()
    victim = victim_path.read_bytes()
    result = extract(victim, use_orphan=False)                           # 이 방법을 뺀 흐름 (조각 포함)
    judged = result["judged"]
    row = {"file": victim_path.name, "interval": label.get("interval", ""), "text_chars": 0, "now": 0,
           "lost_sections": 0, "lost_from_start": 0, "lost_with_block": 0, "from_start": 0, "whole": 0, "start_chars": 0, "wrong_chars": 0, "runs": 0, "found": 0, "taken": 0, "mistaken": 0, "missed": 0,
           "chars": 0, "other_chars": 0, "wrong_bytes": 0}
    entries = original_entries(original_path, raw)
    known_offsets = {e["header_offset"] for e in judged["entries"] + judged["headerless"]}
    runs = orphan_runs(victim, judged)
    row["runs"] = len(runs)

    with zipfile.ZipFile(original_path) as archive:
        truth = {}
        for name, header, start, end, method in entries:
            if not SECTION.match(name):
                continue
            xml = archive.read(name)
            truth[name] = "\n".join(section_text(xml))
            row["text_chars"] += len(truth[name])
            if header in known_offsets or method != zipfile.ZIP_DEFLATED:
                continue
            row["lost_sections"] += 1
            blocks = walk_blocks(raw[start:end])
            from_start = any(a <= start < z for a, z, _ in runs)
            row["lost_from_start"] += from_start
            row["lost_with_block"] += not from_start and any(a <= start + b["start"] // 8 < z for b in blocks[1:] for a, z, _ in runs)
        for item in result["items"]:
            if item["name"] in truth:
                row["now"] += common_prefix_length("\n".join(section_text(item["payload"], keep_tail=True)), truth[item["name"]])
        row["now"] += score_fragments(result["fragments"], original_path)["text"]

        cache = {}
        for fragment in scan(victim, judged):
            row["found"] += 1
            begin = fragment["offset"] + fragment["start_bit"] // 8      # 풀기 시작한 곳 (구간의 시작이 아니다)
            owner = next((e for e in entries if e[2] <= begin < e[3]), None)
            is_section = owner is not None and bool(SECTION.match(owner[0]))
            piece = fragment["data"]
            if owner is not None and owner[4] == zipfile.ZIP_DEFLATED:   # 풀린 바이트를 원본과 대조
                if owner[0] not in cache:
                    positions = {}
                    list(walk_blocks(raw[owner[2]:owner[3]], positions))
                    cache[owner[0]] = (positions, archive.read(owner[0]))
                positions, content = cache[owner[0]]
                offset = positions.get((fragment["offset"] - owner[2]) * 8 + fragment["start_bit"])
                if offset is None or offset + len(piece) > len(content):
                    row["wrong_bytes"] += fragment["known"]
                else:
                    row["wrong_bytes"] += sum(1 for x, y in zip(piece, content[offset:offset + len(piece)]) if x != UNKNOWN and x != y)
            else:
                row["wrong_bytes"] += fragment["known"]                  # 압축되지 않은 엔트리나 엔트리 밖을 '풀었다'
            picked = pick(piece)
            if len(examples) < show:
                examples.append((victim_path.name, owner[0] if owner else "(엔트리 밖)", fragment, lines_of(picked)[:4]))
            if not fragment["is_section"]:
                row["missed"] += is_section
                continue
            row["taken"] += 1
            if is_section and fragment["from_start"]:                    # 처음부터 풀린 section: 본문처럼 앞에서부터 대조한다
                recovered = "\n".join(section_text(piece, keep_tail=True))
                same = common_prefix_length(recovered, truth[owner[0]])
                row["from_start"] += 1
                row["whole"] += fragment["whole"]
                row["start_chars"] += same
                row["wrong_chars"] += len(recovered) - same
                row["chars"] += same
                continue
            if not is_section:
                row["mistaken"] += 1
                row["other_chars"] += sum(len(p["data"].translate(None, bytes(range(0x80, 0xC0)))) for p in picked)
                continue
            scored = score_fragments([dict(fragment, name=owner[0], picked=picked)], original_path)
            row["chars"] += scored["text"]
            row["other_chars"] += scored["other"]
    return row


def rate(part, whole):
    return part / whole if whole else None


def mean(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def pct(value):
    return "     -" if value is None else f"{value * 100:5.1f}%"


def summary_line(label, group):
    total = lambda key: sum(r[key] for r in group)                       # noqa: E731
    now = mean([rate(r["now"], r["text_chars"]) for r in group])
    after = mean([rate(r["now"] + r["chars"], r["text_chars"]) for r in group])
    return (f"{label:<16} {len(group):>4} | 잃은 section {total('lost_sections'):>4} (처음부터 평문 {total('lost_from_start'):>2}, "
            f"새 블록 있음 {total('lost_with_block'):>2}) | "
            f"구간 {total('runs'):>5} → 찾음 {total('found'):>3} → section 으로 봄 {total('taken'):>3} "
            f"(착각 {total('mistaken')}, 놓침 {total('missed')}) | 처음부터 {total('from_start')}개(온전 {total('whole')}) {total('start_chars'):,}자 | "
            f"본문 {total('chars'):>7,}자, 본문 아님 {total('other_chars'):>5,}자 | "
            f"틀린 바이트 {total('wrong_bytes'):,}, 틀린 글자 {total('wrong_chars'):,} | {pct(now)} → {pct(after)}")


def main():
    argv = sys.argv[1:]
    wanted = argv[argv.index("--runs") + 1].split(",") if "--runs" in argv else ["all"]
    show = int(argv[argv.index("--show") + 1]) if "--show" in argv else 0
    print("피해 문서를 실제 흐름대로 판정한 뒤 주인 없는 평문 구간을 훑는다. 복원율은 글자 수 기준, 문서별 값의 평균 (지금 = 조각 포함)")
    rows, examples = [], []
    for run_name, family, pattern, params in simulator.RUNS:
        if wanted != ["all"] and run_name not in wanted:
            continue
        victims = sorted(simulator.run_dir(run_name).glob("*.hwpx"))
        if not victims:
            print(f"[{run_name}] 피해 문서가 없습니다. 먼저 python run_all.py 를 실행하세요.")
            continue
        started = time.perf_counter()
        group = []
        for index, path in enumerate(victims, 1):
            row = {"run": run_name}
            row.update(measure(path, show, examples))
            group.append(row)
            if index % 20 == 0:
                print(f"  [{run_name}] {index}/{len(victims)} ({time.perf_counter() - started:.0f}초)", file=sys.stderr)
        rows += group
        print(summary_line(run_name, group))
        if family == "medusa":
            for interval in sorted({r["interval"] for r in group}, key=str):
                print(summary_line(f"  I={interval}", [r for r in group if r["interval"] == interval]))
    if not rows:
        return 1
    if len({r["run"] for r in rows}) > 1:
        print(summary_line("전체", rows))
    if show:
        print("\n찾은 조각의 예")
        for name, owner, fragment, lines in examples:
            print(f"  {name} · 실제 엔트리 {owner} · 파일 위치 {fragment['offset']:,} · 풀린 {len(fragment['data']):,} B 중 값이 나온 "
                  f"{fragment['known']:,} B · section 낱말 {fragment['section_words']}종류 → "
                  f"{'section 으로 봄' if fragment['is_section'] else '버림'}"
                  + (f" · 처음부터 풀림 (맨 위 요소 {fragment['root']}, {'끝까지 온전' if fragment['whole'] else '중간에서 끊김'})"
                     if fragment["from_start"] else ""))
            known = b" ".join(part for part in fragment["data"][:4000].split(bytes([UNKNOWN])) if len(part) >= 4)
            print(f"      값이 나온 토막(앞부분): {known[:160].decode('utf-8', 'replace')!r}")
            for line in lines:
                print(f"      | {line[:100]}")
    out = ROOT / "results" / "evaluation" / "orphan_gain.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    print(f"→ {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
