"""
app.py — 통합 진입점:  input → 패밀리 판별 → 판정(M2) → 추출(M3) → output + 리포트

피해 문서가 어떤 랜섬웨어(Medusa, Royal, Rhysida, BlackCat, Agenda)에 당했는지 먼저 판별하고,
그 패밀리의 암호화 구간에 맞춰 키 없이 남은 내용을 꺼낸다.

input 폴더에 피해 문서를 넣고 실행하면, 문서마다 output/<이름>/ 에 결과가 나온다.

    report.txt      판별 결과, 판정표, 추출 결과
    _text.txt       본문 텍스트 (얻었을 때)
    _preview.txt    미리보기 텍스트 (얻었을 때)
    그 밖의 파일    건진 엔트리. 앞부분만 건진 것은 .partial

전체 요약은 output/summary.csv 에 쓴다.

실행:
    python app.py                 input 폴더 전체
    python app.py <피해 문서>      지정한 파일만
    python app.py --no-tail       잘린 끝 조각(닫히지 않은 마지막 <hp:t>)을 쓰지 않음 (이전 동작)
    python app.py --rebuild       추가로 DEFLATE 부분 복구(손상 구간 뒤쪽)와 문서 재조립까지 한다
                                  → output/<이름>/rebuild/ 에 새 HWPX 2개(strict, extended), 본문, 보고서
                                  (한글에서 열리는지는 확인하지 않는다. 기본 동작과 summary.csv 는 그대로다)
"""
import csv
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for folder in ("common", "m2_detector", "m3_recovery"):
    sys.path.insert(0, str(ROOT / "modules" / folder))
import extractor                            # noqa: E402
from extractor import extract, save        # noqa: E402
from detector import directory_lines       # noqa: E402
from identify import describe              # noqa: E402

INPUT_DIR = ROOT / "input"
OUTPUT_DIR = ROOT / "output"


def build_report(path, result):
    """한 문서의 리포트 (줄 목록)"""
    judged = result["judged"]
    info = judged["footer"]
    lines = [f"파일: {path.name}"]
    lines.append("[판별]  " + describe(info))
    if info["family"] == "medusa" and info["interval"] != info["table_interval"]:
        lines.append("  주의: 푸터의 간격이 표 값과 다름 (변종일 수 있음)")
    if info["note"]:
        lines.append(f"  주의: {info['note']}")
    for c in info["candidates"] or []:
        same = f" (= {c['same_as']} 와 같은 구간)" if c["same_as"] else ""
        mark = "  ← 선택" if c["mode"] in info["mode"].split(" 또는 ") else ""
        lines.append(f"  후보 {c['mode']:<30} 모순 {c['contradictions']:>3}, 설명 안 됨 {c['unexplained']:>3}{same}{mark}")
    if info["full"]:
        lines.append("  이 문서는 전체가 암호화되어 키 없이 건질 내용이 없음")
    lines.append("")
    lines.append("[판정]  " + ", ".join(f"{state} {count}" for state, count in judged["counts"].items()))
    lines.append(f"  {'상태':<5} {'CRC':<4} {'헤더 위치':>10} {'압축 크기':>10} {'안전 길이':>10}  이름")
    for e in judged["entries"]:
        crc = {True: "일치", False: "불일치", None: "-"}[e["crc_ok"]]
        lines.append(f"  {e['state']:<5} {crc:<4} {e['header_offset']:>12,} {e['compressed_size']:>12,} "
                     f"{e['safe_length']:>12,}  {e['name']}")
    lines.append("")
    lines.append("[목차]")
    lines += ["  " + line for line in directory_lines(judged)]
    lines.append("")
    lines.append("[추출]")
    for item in result["items"]:
        lines.append(f"  [{item['status']:<8}] {len(item['payload']):>11,} / {item['original_size']:>11,} B  {item['name']}"
                     + ("  (목차로 찾음)" if item["from_directory"] else ""))
    chars = sum(len(p) for p in result["text"])
    verified = sum(len(p) for p in result["verified_text"])
    lines.append("")
    lines.append(f"본문: 문단 {len(result['text'])}개, {chars:,}자 (그중 온전한 section 에서 {verified:,}자)")
    for tail in result["tails"]:
        lines.append(f"  잘린 끝 조각: {tail['name']} 의 마지막 {tail['chars']:,}자 (문장이 중간에서 끊겨 있음)")
    lines.append(f"미리보기 텍스트: {format(len(result['preview']), ',') + '자' if result['preview'] else '없음'}")
    for image in result["images"]:
        lines.append(f"이미지: {image['name']} [{image['status']}] {image['kind']} {image['size']:,} B")
    return lines


REBUILD = False     # --rebuild 를 주면 True


def rebuild_document(path, out_dir):
    """복합 복구(목차 + DEFLATE 부분 복구) 결과를 새 HWPX 로 재조립한다. 기존 추출 결과는 건드리지 않는다."""
    import recover_document                  # modules/m3_recovery (필요할 때만 불러온다)
    _result, summary, files = recover_document.recover_file(path, out_dir / "rebuild")
    strict = summary["rebuild"]["strict"]
    body = "피해 문서 본문" if strict["body_from_document"] else ("미리보기 글" if strict["preview_used"] else "본문 없음")
    print(f"    재조립: {body}, 이미지 {strict['images_included']}개, 틀에서 채운 엔트리 {strict['counts']['template']}개"
          f" → {files[0].parent}  (한글 열람은 확인하지 않음)")


def process(path):
    """문서 하나 처리 → 요약 행(dict)"""
    started = time.perf_counter()
    result = extract(path.read_bytes())
    judged = result["judged"]
    row = {"file": path.name, "infected": judged["infected"], "family": "", "confidence": "", "mode": "", "full": "",
           "interval": "", "entries_found": len(judged["entries"]),
           "directory_entries": "", "directory_only": "", "directory_recovered": "",
           "정상": 0, "부분손상": 0, "암호화": 0, "판정불가": 0,
           "text_chars": 0, "verified_text_chars": 0, "tail_chars": 0, "preview_chars": 0,
           "images_complete": 0, "images_partial": 0, "seconds": 0}
    if not judged["infected"]:
        print(f"{path.name}: 감염 흔적 없음 (정상 ZIP) → 건너뜀")
        return row

    out_dir = OUTPUT_DIR / path.stem
    save(result, out_dir)
    lines = build_report(path, result)
    (out_dir / "report.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

    row.update(judged["counts"])
    row.update({
        "family": judged["footer"]["family"], "confidence": judged["footer"]["confidence"],
        "mode": judged["footer"]["mode"], "full": judged["footer"]["full"],
        "interval": judged["footer"].get("interval", ""),
        "directory_entries": judged["directory"]["total"] if judged["directory"] else "",
        "directory_only": len(judged["headerless"]) if judged["directory"] else "",
        "directory_recovered": sum(1 for i in result["items"] if i["from_directory"]) if judged["directory"] else "",
        "text_chars": sum(len(p) for p in result["text"]),
        "verified_text_chars": sum(len(p) for p in result["verified_text"]),
        "tail_chars": sum(t["chars"] for t in result["tails"]),
        "preview_chars": len(result["preview"] or ""),
        "images_complete": sum(1 for i in result["images"] if i["status"] == "complete"),
        "images_partial": sum(1 for i in result["images"] if i["status"] == "partial"),
        "seconds": round(time.perf_counter() - started, 3),
    })
    print(f"{path.name}: {describe(judged['footer'])}\n    정상 {row['정상']} / 부분손상 {row['부분손상']}, "
          f"본문 {row['text_chars']:,}자, 미리보기 {row['preview_chars']:,}자 → {out_dir}")
    if REBUILD:
        try:
            rebuild_document(path, out_dir)
        except Exception as error:               # 재조립이 실패해도 기존 추출 결과는 남는다
            print(f"    재조립 실패 ({type(error).__name__}: {error})")
    return row


def main():
    global REBUILD
    argv = [arg for arg in sys.argv[1:] if arg not in ("--no-tail", "--rebuild")]
    if "--no-tail" in sys.argv[1:]:
        extractor.KEEP_TAIL = False
    REBUILD = "--rebuild" in sys.argv[1:]
    if argv:
        files = [Path(arg) for arg in argv]
    else:
        files = sorted(p for p in INPUT_DIR.glob("*") if p.is_file() and not p.name.startswith("."))
    if not files:
        print(f"처리할 파일이 없습니다. 피해 문서를 여기에 넣으세요: {INPUT_DIR}")
        return 1

    OUTPUT_DIR.mkdir(exist_ok=True)
    rows = []
    for path in files:
        if not path.is_file():
            print(f"{path}: 파일을 찾을 수 없음")
            continue
        try:
            rows.append(process(path))
        except Exception as error:               # 한 문서가 실패해도 나머지는 계속
            print(f"{path.name}: 처리 실패 ({type(error).__name__}: {error})")
    if rows:
        summary = OUTPUT_DIR / "summary.csv"
        with summary.open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)
        print(f"문서 {len(rows)}개 처리 → {summary}")
    return 0


if __name__ == "__main__":
    sys.exit(main())