"""
cd_gain.py — 예비 측정: 목차(중앙 디렉터리)를 쓰면 얼마나 더 건지는가 (M4)

원본만 가지고 계산한다 (피해 문서를 만들지 않는다). 원본의 엔트리 위치 + 패밀리의 암호화 구간으로
"지금 방식"과 "목차를 쓰는 방식"의 결과를 예측해 비교한다. 구현 전에 이득을 보려는 것이다.

    지금 방식     로컬 헤더(PK\\x03\\x04)를 찾아서 엔트리를 안다. 헤더가 암호화되면 그 엔트리는 없는 것이 된다 (식별불가).
    목차 방식     파일 끝의 목차에서 이름·위치·압축 크기·CRC 를 읽는다. 헤더가 암호화된 엔트리도 위치를 안다.
                  단, 목차와 EOCD 가 평문으로 남아 있어야 한다.

헤더가 암호화된 엔트리가 목차 덕분에 어떻게 되는가:

    새로 온전     데이터 전체가 평문 → 통째로 건진다 (CRC 로 확인 가능)
    새로 앞부분   데이터의 첫 바이트는 평문, 뒤쪽이 암호화 → 앞부분만 건진다
    그대로 못 건짐  데이터의 첫 바이트가 암호화 (deflate 는 처음부터 풀어야 한다)

본문 복원율은 원본 section 을 실제로 풀어서 센다 (잘린 끝 조각 포함).

같이 재는 것: 본문 section 의 압축 데이터 중 평문으로 남은 바이트 비율.
    '지금 쓰는 것'은 엔트리 앞에서부터 첫 암호화 바이트 전까지, '남아 있는 것'은 위치와 상관없이 평문인 바이트 전부.
    둘의 차이가 "암호화 구간 뒤에 평문으로 남았지만 지금은 못 쓰는 데이터"다. 이것을 쓰려면 목차만으로는 안 되고
    압축 스트림 중간부터 푸는 기법(deflate 재동기화)이 있어야 한다. 그 기법의 상한으로 읽으면 된다.

같이 확인하는 것 (구현에 필요한 전제):
    목차만으로 데이터 시작 위치를 계산할 수 있는가 = '다음 엔트리의 헤더 위치 - 압축 크기' 가 실제 데이터 시작과 같은가.
    엔트리 뒤에 data descriptor 가 붙거나 엔트리 사이에 빈 공간이 있으면 틀린다.

출력: results/evaluation/cd_gain.csv (문서별), 화면에 실행별 요약

실행:  python modules/m4_evaluation/cd_gain.py
       python modules/m4_evaluation/cd_gain.py --runs royal,blackcat
"""
import csv
import struct
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for folder in ("common", "m1_simulator", "m2_detector", "m3_recovery"):
    sys.path.insert(0, str(ROOT / "modules" / folder))
sys.path.insert(0, str(ROOT / "modules"))
from hwpx_core import encrypted_ranges, inflate_prefix, interval_for, overlaps    # noqa: E402
from detector import classify, safe_length, NORMAL, PARTIAL                        # noqa: E402
from extractor import section_text, SECTION                                       # noqa: E402
from patterns import get_pattern                                                  # noqa: E402
import simulator                                                                  # noqa: E402

ORIGINALS = ROOT / "dataset" / "originals"
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff")


def ranges_for(size, family, pattern, params):
    if family == "medusa":
        return encrypted_ranges(size, interval_for(size))
    return get_pattern(pattern)(size, params)


def chars_of(raw, entry, method, length):
    """엔트리의 압축 데이터 앞 length 바이트로 얻는 본문 글자 수"""
    body = raw[entry["data_offset"]:entry["data_offset"] + length]
    if method == 8:
        body = inflate_prefix(body)[0]
    return len("\n".join(section_text(body, keep_tail=True)))


def measure(path, family, pattern, params):
    raw = path.read_bytes()
    ranges = ranges_for(len(raw), family, pattern, params)
    with zipfile.ZipFile(path) as archive:
        infos = sorted((i for i in archive.infolist() if not i.is_dir()), key=lambda i: i.header_offset)
        directory_start = archive.start_dir
    directory_plain = not overlaps(directory_start, len(raw), ranges)      # 목차 + EOCD 가 통째로 평문인가

    row = {"file": path.name, "size": len(raw), "entries": len(infos), "directory_plain": directory_plain,
           "found_now": 0, "header_lost": 0, "new_complete": 0, "new_prefix": 0, "still_lost": 0,
           "offset_formula_ok": 0, "descriptors": 0,
           "text_chars": 0, "text_now": 0, "text_with_directory": 0,
           "images": 0, "images_now": 0, "images_with_directory": 0,
           "section_bytes": 0, "section_bytes_used_now": 0, "section_bytes_plain": 0}
    for index, info in enumerate(infos):
        name_len, extra_len = struct.unpack_from("<HH", raw, info.header_offset + 26)
        entry = {"header_offset": info.header_offset, "data_offset": info.header_offset + 30 + name_len + extra_len,
                 "compressed_size": info.compress_size, "has_descriptor": False}
        next_header = infos[index + 1].header_offset if index + 1 < len(infos) else directory_start
        row["offset_formula_ok"] += next_header - info.compress_size == entry["data_offset"]
        row["descriptors"] += bool(info.flag_bits & 0x08)

        is_section = bool(SECTION.match(info.filename))
        is_image = info.filename.lower().endswith(IMAGE_EXT)
        total = chars_of(raw, entry, info.compress_type, info.compress_size) if is_section else 0
        row["text_chars"] += total
        row["images"] += is_image

        state = classify(entry, ranges)
        if is_section:
            start, size = entry["data_offset"], info.compress_size
            hidden = sum(max(0, min(e, start + size) - max(b, start)) for b, e in ranges)
            row["section_bytes"] += size
            row["section_bytes_plain"] += size - hidden
            if state in (NORMAL, PARTIAL):
                row["section_bytes_used_now"] += safe_length(entry, ranges)
        if state is not None:                                    # 지금도 찾는 엔트리
            row["found_now"] += 1
            got = 0
            if is_section and state == NORMAL:
                got = total
            elif is_section and state == PARTIAL:
                got = chars_of(raw, entry, info.compress_type, safe_length(entry, ranges))
            row["text_now"] += got
            row["text_with_directory"] += got
            if is_image and state == NORMAL:
                row["images_now"] += 1
                row["images_with_directory"] += 1
            continue

        row["header_lost"] += 1                                  # 헤더가 암호화됨
        start, size = entry["data_offset"], info.compress_size
        if not directory_plain or (size and overlaps(start, start + 1, ranges)):
            row["still_lost"] += 1
        elif overlaps(start, start + size, ranges):
            row["new_prefix"] += 1
            if is_section:
                row["text_with_directory"] += chars_of(raw, entry, info.compress_type, safe_length(entry, ranges))
        else:
            row["new_complete"] += 1
            row["text_with_directory"] += total
            row["images_with_directory"] += is_image
    return row


def rate(part, whole):
    return part / whole if whole else None


def mean(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def pct(value):
    return "    -" if value is None else f"{value * 100:5.1f}%"


def main():
    argv = sys.argv[1:]
    wanted = argv[argv.index("--runs") + 1].split(",") if "--runs" in argv else None
    files = sorted(ORIGINALS.glob("*.hwpx"))
    if not files:
        print(f"원본이 없습니다: {ORIGINALS}")
        return 1
    rows = []
    print(f"원본 {len(files)}개 (비율은 문서별 값의 평균)")
    print(f"{'실행':<16} {'목차 평문':>7} | {'헤더 암호화':>6} → {'새로 온전':>5} {'새로 앞부분':>6} {'못 건짐':>5} | "
          f"{'엔트리: 지금':>9} {'목차':>6} | {'본문: 지금':>8} {'목차':>6} {'늘어난 글자':>9} | {'이미지: 지금':>9} {'목차':>6} | section 평문 바이트: {'지금 쓰는 것':>7} {'남아 있는 것':>7}")
    for run_name, family, pattern, params in simulator.RUNS:
        if wanted and run_name not in wanted:
            continue
        group = []
        for path in files:
            row = {"run": run_name}
            row.update(measure(path, family, pattern, params))
            group.append(row)
        rows += group
        gain = sum(r["text_with_directory"] - r["text_now"] for r in group)
        print(f"{run_name:<16} {sum(r['directory_plain'] for r in group):>4}/{len(group):<4} | "
              f"{sum(r['header_lost'] for r in group):>10} → {sum(r['new_complete'] for r in group):>8} "
              f"{sum(r['new_prefix'] for r in group):>9} {sum(r['still_lost'] for r in group):>7} | "
              f"{pct(mean([rate(r['found_now'], r['entries']) for r in group])):>11} "
              f"{pct(mean([rate(r['found_now'] + r['new_complete'] + r['new_prefix'], r['entries']) for r in group])):>7} | "
              f"{pct(mean([rate(r['text_now'], r['text_chars']) for r in group])):>10} "
              f"{pct(mean([rate(r['text_with_directory'], r['text_chars']) for r in group])):>7} {gain:>12,} | "
              f"{pct(mean([rate(r['images_now'], r['images']) for r in group])):>11} "
              f"{pct(mean([rate(r['images_with_directory'], r['images']) for r in group])):>7} | "
              f"{pct(mean([rate(r['section_bytes_used_now'], r['section_bytes']) for r in group])):>26} "
              f"{pct(mean([rate(r['section_bytes_plain'], r['section_bytes']) for r in group])):>11}")

    entries = sum(r["entries"] for r in rows) // max(1, len({r["run"] for r in rows}))
    first = [r for r in rows if r["run"] == rows[0]["run"]]
    print(f"\n전제 확인 (원본 {len(first)}개, 엔트리 {entries:,}개)")
    print(f"  '다음 헤더 위치 - 압축 크기 = 데이터 시작' 이 맞는 엔트리: {sum(r['offset_formula_ok'] for r in first):,} / {entries:,}")
    print(f"  data descriptor 가 붙은 엔트리: {sum(r['descriptors'] for r in first):,}")

    out = ROOT / "results" / "evaluation" / "cd_gain.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    print(f"→ {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
