"""
detector.py — 엔트리 식별 + 4상태 판정 (M2)

피해 문서 하나만 보고 (원본·라벨·키 없이) 엔트리마다 상태를 정한다.

    정상       헤더와 데이터가 암호화 구간과 겹치지 않음 → 전부 복구 가능 (CRC-32 로 확인)
    부분손상   데이터 앞부분은 멀쩡하고 중간부터 암호화 구간 → 앞부분만 복구 가능
    암호화     데이터 첫 바이트부터 암호화 구간 → 복구 불가
    판정불가   데이터 길이를 알 수 없음 (크기를 데이터 뒤에 적는 ZIP),
               또는 암호화 구간을 모르는 문서에서 CRC-32 가 맞지 않는 엔트리
    (식별불가: 로컬 헤더가 암호화된 엔트리. 헤더로는 찾을 수 없어서 entries 에 나오지 않는다)

목차(중앙 디렉터리)가 평문으로 남아 있으면 그것도 읽는다 (USE_DIRECTORY).
    - 문서에 원래 엔트리가 몇 개 있었고 이름·크기가 무엇인지 안다
    - 헤더가 암호화된 엔트리도 위치를 계산할 수 있다: 데이터 시작 = 다음 엔트리의 헤더 위치 - 압축 크기
      이렇게 찾은 엔트리는 headerless 목록에 따로 넣는다 (entries 는 이전과 같다).
        정상       데이터 전체가 평문이고 CRC-32 가 목차의 값과 같다
        부분손상   데이터 첫 바이트가 평문이고, 데이터 바로 앞에 남은 평문이 파일 이름의 끝과 같다 (위치 확인)
        암호화     데이터 첫 바이트가 암호화 구간
        판정불가   위치를 확인할 수 없음 (CRC 불일치, data descriptor, 계산한 위치가 말이 안 됨)
    헤더와 데이터는 붙어 있어서, 헤더가 암호화되면 데이터 첫 바이트도 대개 암호화돼 있다.
    그래서 목차로 새로 건지는 엔트리는 드물다. 주된 쓸모는 '무엇을 잃었는지'를 보여 주는 것이다.

실행:
    python modules/m2_detector/detector.py <피해 문서>     한 파일의 판정표
    python modules/m2_detector/detector.py                 dataset/sim_medusa_v4 전체 요약
    python modules/m2_detector/detector.py --dir <폴더>     다른 폴더 전체 요약 (예: dataset/sim_royal)

어떤 랜섬웨어인지와 암호화 구간은 common/identify.py 가 정한다. 판정 규칙은 패밀리와 상관없이 같다.
"""
import csv
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "modules" / "common"))
from hwpx_core import find_entries, inflate_prefix, overlaps, read_directory    # noqa: E402
from identify import describe, identify                        # noqa: E402

NORMAL, PARTIAL, ENCRYPTED, UNKNOWN = "정상", "부분손상", "암호화", "판정불가"
STATES = (NORMAL, PARTIAL, ENCRYPTED, UNKNOWN)
USE_DIRECTORY = True     # 목차(중앙 디렉터리)를 읽을지. False 면 이전 동작 (로컬 헤더만)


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


def trusted_directory(data, found, ranges):
    """목차를 읽어서 믿을 만하면 돌려준다. 아니면 None.

    믿는 조건: 구조가 온전히 읽히고, 암호화 구간과 겹치지 않고,
               헤더로 찾은 엔트리가 모두 목차에 같은 위치·같은 압축 크기로 들어 있다.
    """
    directory = read_directory(data)
    if directory is None or overlaps(directory["start"], directory["end"], ranges):
        return None
    listed = {e["header_offset"]: e for e in directory["entries"]}
    for entry in found:
        match = listed.get(entry["header_offset"])
        if match is None or match["name"] != entry["name"]:
            return None
        if not entry["has_descriptor"] and match["compressed_size"] != entry["compressed_size"]:
            return None
    return directory


def judge_headerless(data, listed, ranges, known):
    """목차에만 있는 엔트리(헤더가 암호화됨) 하나의 판정. listed 에 state 등을 붙여 돌려준다."""
    size = listed["compressed_size"]
    start = listed["next_offset"] - size                     # 데이터 시작 = 다음 헤더 위치 - 압축 크기
    entry = dict(listed, data_offset=start, from_directory=True, safe_length=0, crc_ok=None)
    if listed["has_descriptor"] or listed["method"] not in (0, 8) or start < listed["header_offset"] + 30 + listed["name_length"]:
        entry["state"] = UNKNOWN
        return entry
    if not known:                                            # 구간을 모름 → CRC 가 맞는 것만 인정
        entry["crc_ok"] = crc_matches(data, entry)
        entry["state"] = NORMAL if entry["crc_ok"] else UNKNOWN
    elif size and overlaps(start, start + 1, ranges):
        entry["state"] = ENCRYPTED
    elif not overlaps(start, start + size, ranges):
        entry["crc_ok"] = crc_matches(data, entry)
        entry["state"] = NORMAL if entry["crc_ok"] else UNKNOWN
    else:
        # 앞부분만 평문. CRC 로 확인할 수 없으니 데이터 바로 앞에 남은 평문이 파일 이름의 끝인지 본다
        name = listed["name"].encode("utf-8")
        keep = 0
        while keep < len(name) and not overlaps(start - keep - 1, start - keep, ranges):
            keep += 1
        entry["state"] = PARTIAL if keep and data[start - keep:start] == name[-keep:] else UNKNOWN
    if entry["state"] in (NORMAL, PARTIAL):
        entry["safe_length"] = safe_length(entry, ranges)
    return entry


def judge(data):
    """피해 문서 바이트 → 판정 결과 dict.

        infected   감염된 파일로 보는가 (정상 ZIP 이면 False)
        family     판별한 패밀리 ("medusa", "royal", ... / 감염이 아니면 None)
        footer     identify 결과 (패밀리, 원본 크기, 암호화 구간 ...). 감염이 아니면 None
        entries    로컬 헤더로 찾은 엔트리 목록. 각 엔트리에 state, safe_length, crc_ok 가 붙는다
        counts     상태별 개수 (entries 기준)
        directory  목차를 읽었으면 {"start", "end", "total": 목차의 엔트리 수}, 못 읽었으면 None
        headerless 목차에만 있는 엔트리 목록 (헤더가 암호화됨). 형식은 entries 와 같고 from_directory 가 True
    """
    info = identify(data)
    known = info is None or info["ranges"] is not None      # 암호화 구간을 아는가
    ranges = info["ranges"] if info and known else []
    content_end = info["content_end"] if info else len(data)

    entries = []
    for entry in find_entries(data, end=content_end):
        state = classify(entry, ranges)
        if state is None:
            continue
        crc_ok = crc_matches(data, entry) if state == NORMAL else None
        if not known and state == NORMAL and not crc_ok:
            state = UNKNOWN                                  # 구간을 모르면 CRC 가 맞는 것만 정상으로 본다
        entry["state"] = state
        entry["safe_length"] = safe_length(entry, ranges) if state in (NORMAL, PARTIAL) else 0
        entry["crc_ok"] = crc_ok
        entries.append(entry)

    directory, headerless = None, []
    if info is not None and USE_DIRECTORY:
        found = trusted_directory(data, entries, ranges)
        if found is not None:
            directory = {"start": found["start"], "end": found["end"], "total": len(found["entries"])}
            seen = {e["header_offset"] for e in entries}
            headerless = [judge_headerless(data, listed, ranges, known)
                          for listed in found["entries"] if listed["header_offset"] not in seen]

    return {
        "infected": info is not None,
        "family": info["family"] if info else None,
        "footer": info,
        "entries": entries,
        "counts": {s: sum(1 for e in entries if e["state"] == s) for s in STATES},
        "directory": directory,
        "headerless": headerless,
    }


def directory_lines(result):
    """목차로 알게 된 것을 설명하는 줄 목록 (리포트용)"""
    if result["directory"] is None:
        return ["목차: 읽지 못함 (암호화됐거나 없음). 원래 엔트리가 몇 개였는지는 알 수 없음"]
    total = result["directory"]["total"]
    usable = [e for e in result["entries"] + result["headerless"] if e["state"] in (NORMAL, PARTIAL)]
    lines = [f"목차: 원래 엔트리 {total}개 중 {len(usable)}개 복구 "
             f"(정상 {sum(1 for e in usable if e['state'] == NORMAL)}, 부분손상 {sum(1 for e in usable if e['state'] == PARTIAL)}) / "
             f"헤더가 암호화돼 목차로만 아는 엔트리 {len(result['headerless'])}개"]
    for e in result["headerless"]:
        lines.append(f"  목차로만 앎 [{e['state']}] {e['original_size']:>11,} B  {e['name']}")
    return lines


# ---------------------------------------------------------------- 출력
def print_one(path):
    data = path.read_bytes()
    result = judge(data)
    print(f"{path.name}  ({len(data):,} B)")
    print("  " + describe(result["footer"]))
    if result["footer"] and result["footer"]["note"]:
        print(f"  주의: {result['footer']['note']}")
    print(f"  {'상태':<5} {'CRC':<4} {'헤더 위치':>10} {'압축 크기':>10} {'안전 길이':>10}  이름")
    for e in result["entries"]:
        crc = {True: "일치", False: "불일치", None: "-"}[e["crc_ok"]]
        print(f"  {e['state']:<5} {crc:<4} {e['header_offset']:>12,} {e['compressed_size']:>12,} "
              f"{e['safe_length']:>12,}  {e['name']}")
    print("  합계: " + ", ".join(f"{state} {count}" for state, count in result["counts"].items() if count))
    for line in directory_lines(result):
        print("  " + line)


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
            "file": path.name, "family": info.get("family", ""), "interval": info.get("mode", ""),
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
        print(f"  {interval or '(감염 아님)'}: 문서 {len(group)}개, 찾은 엔트리 {total}개 → "
              + ", ".join(f"{s} {sum(r[s] for r in group)}" for s in STATES)
              + f" / 본문 section: 정상 {sum(r['section_normal'] for r in group)}, "
                f"부분손상 {sum(r['section_partial'] for r in group)}, "
                f"하나도 못 찾은 문서 {sum(1 for r in group if r['section_normal'] + r['section_partial'] == 0)}개")
    print(f"  CRC 불일치(정상 판정인데 CRC 가 틀림): {sum(r['crc_mismatch'] for r in rows)}개")
    print(f"  → {csv_path}")
    return 0


def main():
    if len(sys.argv) > 2 and sys.argv[1] == "--dir":
        return print_all(Path(sys.argv[2]))
    if len(sys.argv) > 1:
        print_one(Path(sys.argv[1]))
        return 0
    return print_all(ROOT / "dataset" / "sim_medusa_v4")


if __name__ == "__main__":
    sys.exit(main())