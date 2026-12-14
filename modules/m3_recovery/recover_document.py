"""
recover_document.py — 피해 문서 1개를 복구해서 새 HWPX 로 재조립한다 (M3, 한 번에 실행)

흐름
    1. 엔트리 찾기      로컬 헤더 + 목차(Central Directory)
    2. 손상 구간        패밀리 판별(identify)이 알려 주면 그것을, 못 알려 주면 엔트리 내부 탐색으로 스스로 계산
    3. 복구            CRC 확인(Complete) / 앞부분(Partial) / DEFLATE 재동기화(Resync, Fragment)
    4. 재조립          Strict(확인된 것만) 와 Extended(조각을 '[복구 도구]' 부록으로) 두 가지

피해 문서는 읽기만 한다. 결과는 --out 폴더에 새 파일로 쓴다.
한글(한컴오피스)에서 열리는지는 이 도구가 확인하지 않는다. 직접 열어 확인해야 한다.

실행:  python3 modules/m3_recovery/recover_document.py <피해 문서.hwpx> --out <결과 폴더>
"""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import engine   # noqa: E402
import rebuild  # noqa: E402


def recover_file(path, out_dir, template_path=None):
    path, out_dir = Path(path), Path(out_dir)
    data = path.read_bytes()
    result = engine.recover(data)
    template = rebuild.load_template(template_path or HERE / "blank_template.hwpx")
    out_dir.mkdir(parents=True, exist_ok=True)
    written, reports = [], {}
    for mode in ("strict", "extended"):
        built, report = rebuild.rebuild(result, template, mode)
        target = out_dir / f"{path.stem}_복구_{mode}.hwpx"
        if target.resolve() == path.resolve():
            raise ValueError("결과 파일이 입력 파일과 같습니다. 다른 폴더를 지정하세요.")
        target.write_bytes(built)
        written.append(target)
        reports[mode] = report
    lines = []
    for name, section in result["sections"].items():
        lines.append(f"=== {name} | 등급 {section['grade']} | 출처 {section['origin']} | "
                     f"CRC {'확인' if section['crc_verified'] else '미확인'}")
        if section["payload"]:
            lines += engine.section_paragraphs(section["payload"])
        if section["resync_elements"]:
            lines += [f"--- 손상 뒤에서 확정된 글자 요소 {len(section['resync_elements'])}개"] + section["resync_elements"]
        if section["resync_fragments"]:
            lines += [f"--- 문자 조각 {len(section['resync_fragments'])}개 (위치 미확정)"] + section["resync_fragments"]
    if result["preview"]:
        lines += ["=== 미리보기 텍스트 (CRC 확인)", result["preview"]["text"]]
    text_path = out_dir / f"{path.stem}_복구_본문.txt"
    text_path.write_text("\n".join(lines), encoding="utf-8")
    probe = result["probe"] or {"counts": {}, "entries": []}
    summary = {
        "input": path.name, "size": len(data),
        "damage_ranges_source": {"identify": "패밀리 판별 모듈", "given": "직접 제공", "probe": "엔트리 내부 탐색(자체 계산)",
                                 "none": "손상 구간 없음 또는 계산 불가"}[result["ranges_source"]],
        "damage_ranges": [list(r) for r in result["ranges"]],
        "damage_bytes": sum(b - a for a, b in result["ranges"]),
        "probe": {"counts": probe["counts"],
                  "damaged_entries": [e for e in probe["entries"] if e["state"] != "clean"]},
        "central_directory": result["cd"],
        "entries": [{"name": e["name"], "grade": e["grade"], "origin": e["origin"], "location": e["location"],
                     "crc_verified": e["crc_verified"], "bytes": len(e["payload"]), "reason": e["reason"]}
                    for e in result["entries"]],
        "failures": result["failures"],
        "rebuild": reports,
        "notice": "한글에서 열리는지는 확인하지 않았습니다. 자체 계산한 손상 구간은 추정값이며 CRC 로 확인된 것만 'Complete' 입니다.",
    }
    report_path = out_dir / f"{path.stem}_복구_보고서.json"
    report_path.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return result, summary, written + [text_path, report_path]


def main():
    parser = argparse.ArgumentParser(description="피해 HWPX 복구 + 재조립")
    parser.add_argument("document")
    parser.add_argument("--out", required=True)
    parser.add_argument("--template", default=None)
    args = parser.parse_args()
    result, summary, files = recover_file(args.document, args.out, args.template)
    grades = {}
    for entry in summary["entries"]:
        grades[entry["grade"]] = grades.get(entry["grade"], 0) + 1
    strict = summary["rebuild"]["strict"]
    print(f"{summary['input']}  ({summary['size']:,} B)")
    print(f"  손상 구간: {summary['damage_ranges_source']} · {len(summary['damage_ranges'])}곳 · {summary['damage_bytes']:,} B")
    print(f"  목차 레코드 {summary['central_directory']['records']}개, 헤더 잃은 엔트리 {summary['central_directory']['located']}개")
    print("  엔트리 등급: " + ", ".join(f"{k} {v}" for k, v in grades.items()) + f" · 실패 {len(summary['failures'])}")
    print(f"  재조립: 본문 {'피해 문서에서' if strict['body_from_document'] else ('미리보기에서' if strict['preview_used'] else '없음')}"
          f" · 이미지 {strict['images_included']}개 · 틀에서 채운 엔트리 {strict['counts']['template']}개")
    print("  한글 열람: 확인하지 않음 (직접 열어 보세요)")
    for path in files:
        print("  →", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
