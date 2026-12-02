"""
detector.py — 엔트리 식별 + 4상태 판정 (M2)

피해 문서 하나만 보고 (원본·라벨·키 없이) 엔트리마다 상태를 정한다.

    정상       헤더와 데이터가 암호화 구간과 겹치지 않음 → 전부 복구 가능 (CRC-32 로 확인)
    부분손상   데이터 앞부분은 멀쩡하고 중간부터 암호화 구간 → 앞부분만 복구 가능
    암호화     데이터 첫 바이트부터 암호화 구간 → 복구 불가
    판정불가   데이터 길이를 알 수 없음 (크기를 데이터 뒤에 적는 ZIP)
    (식별불가: 로컬 헤더가 암호화된 엔트리. 피해 문서에서는 찾을 수 없어서 목록에 나오지 않는다)

실행:
    python modules/m2_detector/detector.py <피해 문서>     한 파일의 판정표
    python modules/m2_detector/detector.py                 dataset/sim_medusa_v4 전체 요약
"""
import csv
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "modules" / "common"))
from hwpx_core import find_entries, inflate_prefix, overlaps    # noqa: E402
from footer import locate                                       # noqa: E402

NORMAL, PARTIAL, ENCRYPTED, UNKNOWN = "정상", "부분손상", "암호화", "판정불가"
STATES = (NORMAL, PARTIAL, ENCRYPTED, UNKNOWN)


def classify(entry, ranges):
    """엔트리 하나의 상태. 로컬 헤더가 암호화 구간에 걸리면 None (= 식별불가, 가짜 헤더로 본다)."""
    header, start = entry["header_offset"], entry["data_offset"]
    size = entry["compressed_size"]
    if overlaps(header, start, ranges):          # 헤더 전체(30 B + 이름 + extra)를 본다
        return None
    if entry["has_descriptor"]:
        return UNKNOWN
    if size == 0:
        return NORMAL                            # 빈 엔트리
    if overlaps(start, start + 1, ranges):
        return ENCRYPTED
    if overlaps(start, start + size, ranges):
        return PARTIAL
    return NORMAL


def safe_length(entry, ranges):
    """데이터 시작부터 첫 암호화 바이트 앞까지의 길이 (= 안전하게 쓸 수 있는 압축 바이트 수)."""
    start, size = entry["data_offset"], entry["compressed_size"]
    hits = [max(r_start, start) for r_start, r_end in ranges if r_start < start + size and r_end > start]
    return min(hits) - start if hits else size


def crc_matches(data, entry):
    """'정상' 엔트리를 실제로 풀어서 크기와 CRC-32 가 헤더와 같은지 확인."""
    start = entry["data_offset"]
    body = data[start:start + entry["compressed_size"]]
    if entry["method"] == 8:
        body, finished, _ = inflate_prefix(body)
        if not finished:
            return False
    return len(body) == entry["original_size"] and (zlib.crc32(body) & 0xFFFFFFFF) == entry["crc32"]


def judge(data):
    """피해 문서 바이트 → 판정 결과 dict.

        infected   Medusa 푸터가 있는가
        footer     footer.locate 결과 (원본 크기, 간격, 암호화 구간 ...)
        entries    엔트리 목록. 각 엔트리에 state, safe_length, crc_ok 가 붙는다
        counts     상태별 개수
    """
    info = locate(data)
    ranges = info["ranges"] if info else []
    content_end = info["content_end"] if info else len(data)

    entries = []
    for entry in find_entries(data, end=content_end):
        state = classify(entry, ranges)
        if state is None:
            continue
        entry["state"] = state
        entry["safe_length"] = safe_length(entry, ranges) if state in (NORMAL, PARTIAL) else 0
        entry["crc_ok"] = crc_matches(data, entry) if state == NORMAL else None
        entries.append(entry)

    return {
        "infected": info is not None,
        "footer": info,
        "entries": entries,
        "counts": {s: sum(1 for e in entries if e["state"] == s) for s in STATES},
    }


# ---------------------------------------------------------------- 출력
def print_one(path):
    data = path.read_bytes()
    result = judge(data)
    print(f"{path.name}  ({len(data):,} B)")
    if result["infected"]:
        info = result["footer"]
        print(f"  원본 {info['original_size']:,} B, 간격 I={info['interval']}, 암호화 구간 {len(info['ranges'])}개")
    else:
        print("  Medusa 푸터 없음: 감염된 파일이 아닌 것으로 보고 무결성만 확인")
    print(f"  {'상태':<5} {'CRC':<4} {'헤더 위치':>10} {'압축 크기':>10} {'안전 길이':>10}  이름")
    for e in result["entries"]:
        crc = {True: "일치", False: "불일치", None: "-"}[e["crc_ok"]]
        print(f"  {e['state']:<5} {crc:<4} {e['header_offset']:>12,} {e['compressed_size']:>12,} "
              f"{e['safe_length']:>12,}  {e['name']}")
    print("  합계: " + ", ".join(f"{state} {count}" for state, count in result["counts"].items() if count))


def print_all(folder):
    files = sorted(folder.glob("*.hwpx"))
    if not files:
        print(f"피해 문서가 없습니다: {folder}")
        return 1
    out_dir = ROOT / "results" / "detection"
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for path in files:
        result = judge(path.read_bytes())
        info = result["footer"] or {}
        sections = [e for e in result["entries"] if e["name"].startswith("Contents/section")]
        rows.append({
            "file": path.name, "interval": info.get("interval", ""),
            "entries": len(result["entries"]), **result["counts"],
            "crc_mismatch": sum(1 for e in result["entries"] if e["crc_ok"] is False),
            "section_normal": sum(1 for e in sections if e["state"] == NORMAL),
            "section_partial": sum(1 for e in sections if e["state"] == PARTIAL),
        })
    csv_path = out_dir / "judge_summary.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    print(f"피해 문서 {len(rows)}개 판정")
    for interval in sorted({r["interval"] for r in rows}, key=str):
        group = [r for r in rows if r["interval"] == interval]
        total = sum(r["entries"] for r in group)
        print(f"  간격 I={interval}: 문서 {len(group)}개, 찾은 엔트리 {total}개 → "
              + ", ".join(f"{s} {sum(r[s] for r in group)}" for s in STATES)
              + f" / 본문 section: 정상 {sum(r['section_normal'] for r in group)}, "
                f"부분손상 {sum(r['section_partial'] for r in group)}, "
                f"하나도 못 찾은 문서 {sum(1 for r in group if r['section_normal'] + r['section_partial'] == 0)}개")
    print(f"  CRC 불일치(정상 판정인데 CRC 가 틀림): {sum(r['crc_mismatch'] for r in rows)}개")
    print(f"  → {csv_path}")
    return 0


def main():
    if len(sys.argv) > 1:
        print_one(Path(sys.argv[1]))
        return 0
    return print_all(ROOT / "dataset" / "sim_medusa_v4")


if __name__ == "__main__":
    sys.exit(main())