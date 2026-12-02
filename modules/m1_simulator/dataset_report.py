"""
dataset_report.py — 원본 데이터셋 점검 + HWPX 구조 통계 (M1, 1주차)

dataset/originals 의 HWPX 를 전부 열어 보고
    1) 샘플로 쓸 수 있는지 점검한다 (ZIP 으로 열리는가, CRC 가 맞는가, mimetype, 본문 section 존재, 중복)
    2) 실제 문서의 구조를 센다 (엔트리 구성, 압축 방식, 크기 분포) → 구조 분석 문서의 근거 자료

출력
    results/dataset/manifest.csv     문서별 한 줄
    docs/dataset_report.md           요약 (구조 분석 문서에 붙여 쓸 수 있는 표)

실행:  python modules/m1_simulator/dataset_report.py
"""
import csv
import hashlib
import re
import statistics
import sys
import zipfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ORIGINALS = ROOT / "dataset" / "originals"
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff")
BLOCK = 4096


def size_band(size):
    if size < 8 * 1024:
        return "8KB 미만 (I=1)"
    if size < 1024 * 1024:
        return "8KB~1MB (I=4)"
    if size < 20 * 1024 * 1024:
        return "1MB~20MB (I=512)"
    return "20MB 이상"


def kind_of(name):
    """엔트리 이름 → 종류"""
    if name in ("mimetype", "version.xml", "settings.xml"):
        return name
    if name == "Contents/header.xml":
        return "header.xml"
    if name == "Contents/content.hpf":
        return "content.hpf"
    if re.match(r"^Contents/section\d+\.xml$", name):
        return "section*.xml"
    if name == "Preview/PrvText.txt":
        return "PrvText.txt"
    if name.startswith("Preview/"):
        return "PrvImage"
    if name.startswith("META-INF/"):
        return "META-INF/*"
    if name.startswith("BinData/"):
        return "BinData 이미지" if name.lower().endswith(IMAGE_EXT) else "BinData 기타"
    return "그 밖"


def inspect(path):
    raw = path.read_bytes()
    row = {"file": path.name, "size": len(raw), "band": size_band(len(raw)),
           "sha256": hashlib.sha256(raw).hexdigest(), "status": "ok", "reason": "",
           "entries": 0, "sections": 0, "images": 0, "descriptor_entries": 0}
    details = []          # (종류, 압축 방식, 압축 크기, 헤더 위치)
    try:
        with zipfile.ZipFile(path) as archive:
            broken = archive.testzip()                       # 모든 엔트리를 풀어 CRC 확인
            if broken is not None:
                row["status"], row["reason"] = "invalid", f"CRC 오류: {broken}"
            infos = [info for info in archive.infolist() if not info.is_dir()]
            for info in infos:
                details.append((kind_of(info.filename), info.compress_type, info.compress_size, info.header_offset))
                row["descriptor_entries"] += bool(info.flag_bits & 0x08)
            row["entries"] = len(infos)
            row["sections"] = sum(1 for d in details if d[0] == "section*.xml")
            row["images"] = sum(1 for d in details if d[0] == "BinData 이미지")
            names = [info.filename for info in infos]
            if "mimetype" not in names or archive.read("mimetype").strip() != b"application/hwp+zip":
                row["status"], row["reason"] = "invalid", "mimetype 이 application/hwp+zip 이 아님"
            elif not row["sections"]:
                row["status"], row["reason"] = "invalid", "Contents/section*.xml 없음"
    except Exception as error:
        row["status"], row["reason"] = "invalid", f"{type(error).__name__}: {error}"
    return row, details


def main():
    files = sorted(ORIGINALS.glob("*.hwpx"))
    if not files:
        print(f"원본이 없습니다: {ORIGINALS}")
        return 1
    rows, all_details, per_doc_kinds, orders = [], [], [], Counter()
    seen = {}
    for path in files:
        row, details = inspect(path)
        if row["sha256"] in seen and row["status"] == "ok":
            row["status"], row["reason"] = "duplicate", f"{seen[row['sha256']]} 와 내용이 같음"
        seen.setdefault(row["sha256"], row["file"])
        rows.append(row)
        if row["status"] == "ok":
            all_details += details
            per_doc_kinds.append({d[0] for d in details})
            order = []
            for d in details:                                # 종류가 바뀔 때만 기록 → 엔트리 순서의 모양
                if not order or order[-1] != d[0]:
                    order.append(d[0])
            orders[" → ".join(order)] += 1

    out_csv = ROOT / "results" / "dataset" / "manifest.csv"
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with out_csv.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    good = [r for r in rows if r["status"] == "ok"]
    lines = ["# 데이터셋 점검 결과 (자동 생성)", "",
             f"`python modules/m1_simulator/dataset_report.py` 가 `dataset/originals` 를 읽어 만든 문서다.", "",
             "## 1. 샘플 점검", "",
             f"- 전체 {len(rows)}개: 사용 가능 {len(good)}개, 중복 {sum(1 for r in rows if r['status'] == 'duplicate')}개, "
             f"부적합 {sum(1 for r in rows if r['status'] == 'invalid')}개",
             f"- 크기를 데이터 뒤에 적는(data descriptor) 엔트리가 있는 문서: {sum(1 for r in good if r['descriptor_entries'])}개", ""]
    for r in rows:
        if r["status"] != "ok":
            lines.append(f"  - {r['status']}: {r['file']} ({r['reason']})")
    lines += ["", "| 크기 구간 | 문서 수 | 엔트리 수(중앙값) | section 수(중앙값) | 이미지 수(중앙값) |", "|---|---|---|---|---|"]
    for band in ("8KB 미만 (I=1)", "8KB~1MB (I=4)", "1MB~20MB (I=512)", "20MB 이상"):
        group = [r for r in good if r["band"] == band]
        if group:
            lines.append(f"| {band} | {len(group)} | {statistics.median(r['entries'] for r in group):g} | "
                         f"{statistics.median(r['sections'] for r in group):g} | {statistics.median(r['images'] for r in group):g} |")
        else:
            lines.append(f"| {band} | 0 | - | - | - |")

    lines += ["", "## 2. 엔트리 구성", "", "| 종류 | 들어 있는 문서 | 엔트리 수 | 무압축(0) | deflate(8) | 압축 크기 중앙값 | 12,288 B 초과 |", "|---|---|---|---|---|---|---|"]
    for kind in ("mimetype", "version.xml", "header.xml", "section*.xml", "content.hpf", "settings.xml",
                 "PrvText.txt", "PrvImage", "META-INF/*", "BinData 이미지", "BinData 기타", "그 밖"):
        group = [d for d in all_details if d[0] == kind]
        if not group:
            continue
        docs = sum(1 for kinds in per_doc_kinds if kind in kinds)
        over = sum(1 for d in group if d[2] > 3 * BLOCK)
        lines.append(f"| {kind} | {docs}/{len(good)} | {len(group)} | {sum(1 for d in group if d[1] == 0)} | "
                     f"{sum(1 for d in group if d[1] == 8)} | {statistics.median(d[2] for d in group):,.0f} B | "
                     f"{over} ({over * 100 // len(group)}%) |")
    lines += ["", "12,288 B(3블록)는 간격 I=4 에서 평문이 이어지는 최대 길이다. 압축 크기가 이보다 큰 엔트리는 "
              "1MB 미만 문서에서 반드시 암호화 블록에 걸린다.", ""]

    first_block = Counter(d[0] for d in all_details if d[3] < BLOCK)
    lines += ["## 3. 첫 블록(0 ~ 4,096 B)에 헤더가 있는 엔트리", "",
              "Medusa 는 첫 블록을 항상 암호화하므로 여기 헤더가 있는 엔트리는 피해 문서에서 찾을 수 없다.", "",
              "| 종류 | 엔트리 수 |", "|---|---|"]
    lines += [f"| {kind} | {count} |" for kind, count in first_block.most_common()]

    lines += ["", "## 4. 엔트리가 놓인 순서 (종류가 바뀌는 지점만)", ""]
    for order, count in orders.most_common(5):
        lines.append(f"- {count}개 문서: {order}")
    report = ROOT / "docs" / "dataset_report.md"
    report.parent.mkdir(exist_ok=True)
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print("\n".join(lines))
    print(f"\n→ {out_csv}\n→ {report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())