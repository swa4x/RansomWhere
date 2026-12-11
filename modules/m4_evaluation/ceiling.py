"""
ceiling.py — 예비 측정: 복구 상한 (M4, 1주차)

원본만 가지고 "이 문서가 Medusa 에 감염되면 엔트리가 어떻게 되는가"를 계산한다.
피해 문서를 만들 필요가 없다 (원본 목차의 실제 위치 + Medusa 규칙으로 예측).

    정상 비율   = 정상 엔트리 수 / 전체 엔트리 수                 ← 일정표의 '원본 대비 정상 엔트리 비율'
    복구 상한   = (정상 + 부분손상) 엔트리 수 / 전체 엔트리 수     ← 조금이라도 건질 수 있는 엔트리
    정상 바이트 = 정상 엔트리의 원본 크기 합 / 전체 원본 크기 합

출력: results/evaluation/ceiling.csv   (--pattern 을 주면 ceiling_<패턴>.csv)

실행:  python modules/m4_evaluation/ceiling.py
       python modules/m4_evaluation/ceiling.py --pattern royal_partial
       python modules/m4_evaluation/ceiling.py --pattern royal_partial --param percent=30
"""
import csv
import re
import struct
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for folder in ("common", "m2_detector"):
    sys.path.insert(0, str(ROOT / "modules" / folder))
sys.path.insert(0, str(ROOT / "modules"))
from hwpx_core import encrypted_ranges, interval_for      # noqa: E402
from detector import classify, NORMAL, PARTIAL, ENCRYPTED  # noqa: E402
from patterns import get_pattern                           # noqa: E402

ORIGINALS = ROOT / "dataset" / "originals"
SECTION = re.compile(r"^Contents/section\d+\.xml$")
UNFOUND = "식별불가"


def predict(path, pattern=None, params=None):
    """pattern 을 주지 않으면 지금까지처럼 Medusa 규칙. 주면 그 패턴 함수의 구간으로 예측한다.
    (pattern 을 줄 때 interval 칸에는 패턴 이름이 들어간다)"""
    raw = path.read_bytes()
    if pattern is None:
        interval = interval_for(len(raw))
        ranges = encrypted_ranges(len(raw), interval)
    else:
        interval = pattern
        ranges = get_pattern(pattern)(len(raw), params)
    counts = {NORMAL: 0, PARTIAL: 0, ENCRYPTED: 0, UNFOUND: 0}
    sections = {NORMAL: 0, PARTIAL: 0, ENCRYPTED: 0, UNFOUND: 0}
    normal_bytes = total_bytes = 0
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            name_len, extra_len = struct.unpack_from("<HH", raw, info.header_offset + 26)
            entry = {"header_offset": info.header_offset,
                     "data_offset": info.header_offset + 30 + name_len + extra_len,
                     "compressed_size": info.compress_size, "has_descriptor": False}
            state = classify(entry, ranges) or UNFOUND
            counts[state] += 1
            total_bytes += info.file_size
            if state == NORMAL:
                normal_bytes += info.file_size
            if SECTION.match(info.filename):
                sections[state] += 1
    total = sum(counts.values())
    return {
        "file": path.name, "size": len(raw), "interval": interval, "entries": total,
        "정상": counts[NORMAL], "부분손상": counts[PARTIAL], "암호화": counts[ENCRYPTED], "식별불가": counts[UNFOUND],
        "normal_rate": round(counts[NORMAL] / total, 4) if total else 0,
        "ceiling_rate": round((counts[NORMAL] + counts[PARTIAL]) / total, 4) if total else 0,
        "normal_bytes_rate": round(normal_bytes / total_bytes, 4) if total_bytes else 0,
        "section_정상": sections[NORMAL], "section_부분손상": sections[PARTIAL],
        "section_못건짐": sections[ENCRYPTED] + sections[UNFOUND],
    }


def parse_args(argv):
    """--pattern 이름, --param 키=값 (여러 번 가능, 값은 정수로 읽고 안 되면 글자 그대로)"""
    pattern, params = None, {}
    args = list(argv)
    while args:
        flag = args.pop(0)
        if flag == "--pattern":
            pattern = args.pop(0)
        elif flag == "--param":
            key, value = args.pop(0).split("=", 1)
            try:
                params[key] = int(value)
            except ValueError:
                params[key] = value
        else:
            raise SystemExit(f"모르는 옵션: {flag}")
    return pattern, params or None


def main():
    pattern, params = parse_args(sys.argv[1:])
    files = sorted(ORIGINALS.glob("*.hwpx"))
    if not files:
        print(f"원본이 없습니다: {ORIGINALS}")
        return 1
    rows = [predict(path, pattern, params) for path in files]
    name = "ceiling.csv" if pattern is None else f"ceiling_{pattern}.csv"
    out = ROOT / "results" / "evaluation" / name
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    def mean(group, key):
        return sum(r[key] for r in group) / len(group)

    print(f"원본 {len(rows)}개의 감염 결과 예측 (비율은 문서별 값의 평균)")
    print(f"{'간격':>6} {'문서':>4} | {'정상 비율':>8} {'복구 상한':>8} {'정상 바이트':>9} | 본문 section: 정상 / 부분손상 / 못 건짐")
    for interval in sorted({r["interval"] for r in rows}, key=str):
        group = [r for r in rows if r["interval"] == interval]
        print(f"{(('I=' + str(interval)) if pattern is None else interval):>6} {len(group):>5} | {mean(group, 'normal_rate'):>10.1%} {mean(group, 'ceiling_rate'):>10.1%} "
              f"{mean(group, 'normal_bytes_rate'):>11.1%} | "
              f"{sum(r['section_정상'] for r in group):>5} / {sum(r['section_부분손상'] for r in group)} / {sum(r['section_못건짐'] for r in group)}")
    print(f"→ {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())