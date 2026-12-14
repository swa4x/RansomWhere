"""
make_samples.py — 한글(한컴오피스)에서 직접 열어 볼 재조립 샘플 만들기 (M4)

evaluate_engine.py 의 문서별 결과에서 사례를 골라, 같은 손상(무해 재현 또는 검증용 피해 파일)을 다시 만들고
복구·재조립한 결과를 폴더에 저장한다. 원본은 사본만 만든다(읽기 전용).

사례 폴더마다
    1_원본.hwpx            비교용 원본 사본
    2_손상본.hwpx          복구기에 들어간 입력 (무해 재현: 손상 구간이 0xA5 / 검증용 피해 파일: 그대로)
    3_기존_추출.txt        기존 방식(extractor)이 건진 본문
    4_개선_추출.txt        엔진이 건진 본문 (등급별로 구분)
    5_재조립_strict.hwpx   6_재조립_extended.hwpx
    보고서.json            엔트리 출처(recovered / repaired / template / generated), 참조 검사 결과
열람_체크리스트.csv 에 한글에서 열어 본 결과를 직접 적는다. 이 스크립트는 열람 여부를 기록하지 않는다.

실행:  python modules/m4_evaluation/make_samples.py --originals dataset/originals --victims dataset --out samples
       (--victims 에는 dataset 폴더, 또는 sim_<실행 이름> 폴더 하나를 준다. 먼저 python run_all.py 를 돌려 둔다)
"""
import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "modules" / "m4_evaluation"))
import evaluate_engine as X  # noqa: E402
from evaluate_engine import F, detector, engine, rebuild  # noqa: E402

DIR = ROOT / "results" / "evaluation" / "engine"
LIMIT = 6 * 1024 * 1024


AVAILABLE = set()            # --originals 폴더에 있는 파일 이름 (main 이 채운다)


def rows(run):
    """실행의 문서별 결과. 지금 원본 폴더의 문서만 돌려준다.

    시뮬레이터 피해 문서로 잰 결과(docs_<실행>_victims.csv)를 먼저 보고, 거기에 지금 원본이 없으면
    무해 재현 결과(docs_<실행>.csv)를 본다. 결과 파일이 다른 원본 세트로 잰 것이면 빈 목록이 된다.
    """
    base = run[:-len("_victims")] if run.endswith("_victims") else run
    for path in (DIR / f"docs_{base}_victims.csv", DIR / f"docs_{base}.csv"):
        found = [r for r in _read(path) if not AVAILABLE or r["file"] in AVAILABLE]
        if found:
            return found
    return []


def _read(path):
    if not path.is_file():
        return []
    out = []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for r in csv.DictReader(handle):
            if r["error"]:
                continue
            for k, v in r.items():
                if k not in ("run", "label", "source", "file", "size_group", "akira_mode", "cause", "error",
                             "ext_false_samples"):
                    try:
                        r[k] = float(v) if "." in v else int(v)
                    except ValueError:
                        r[k] = 0
            out.append(r)
    return out


def pick(run, key, where=lambda r: True):
    cands = [r for r in rows(run) if r["size"] <= LIMIT and r["truth_chars"] and where(r)]
    return max(cands, key=key)["file"] if cands else None


CASES = [  # (폴더 이름, 실행, 고르는 기준 설명, 선택 함수)
    ("01_정상복구_Medusa대형", "medusa_v4", "본문이 온전한 문서",
     lambda: pick("medusa_v4", lambda r: -r["size"], lambda r: r["B2_elem"] == r["truth_chars"] and r["size_group"] == "1MiB 이상")),
    ("02_본문일부_손상표시_Medusa", "medusa_v4", "본문 앞부분만 복구, 손상 지점 안내 문단 포함",
     lambda: pick("medusa_v4", lambda r: r["B2_elem"], lambda r: 0 < r["B2_elem"] < 0.7 * r["truth_chars"])),
    ("03_DEFLATE추가복구_Medusa", "medusa_v4", "재동기화 조각이 가장 많은 문서",
     lambda: pick("medusa_v4", lambda r: r["E_frag"] - r["B2_elem"], lambda r: r["E_frag"] > r["B2_elem"])),
    ("04_목차보조복구_Rhysida", "rhysida", "목차(CD)로 찾은 본문에서 가장 많이 건진 문서",
     lambda: pick("rhysida", lambda r: r["cd_section_gain"] + r["E_frag"] - r["B2_elem"], lambda r: r["cd_sections"] > 0)),
    ("05_이미지포함_Akira", "akira", "CRC 확인 이미지가 많은 문서",
     lambda: pick("akira", lambda r: r["strict_images"], lambda r: r["strict_images"] > 0 and r["B2_elem"] > 0)),
    ("06_미리보기만_AkiraSmall", "akira", "본문은 못 건지고 미리보기 텍스트만 있는 문서",
     lambda: pick("akira", lambda r: r["preview_chars_ok"], lambda r: r["preview_only"] == 1)),
    ("07_Rhysida_재조립", "rhysida", "본문이 온전히 남은 Rhysida 문서",
     lambda: pick("rhysida", lambda r: -r["size"], lambda r: r["B2_elem"] == r["truth_chars"])),
    ("08_PLAY_Alternate_재조립", "play_alternate", "목차 보조 + 재동기화가 적용된 문서 (없으면 본문 온전)",
     lambda: pick("play_alternate", lambda r: r["E_frag"] - r["B2_elem"], lambda r: r["E_frag"] > r["B2_elem"])
     or pick("play_alternate", lambda r: -r["size"], lambda r: r["B2_elem"] > 0)),
    ("09_Akira_Large_재조립", "akira", "Akira Large 문서",
     lambda: pick("akira", lambda r: -r["size"], lambda r: r["akira_mode"] == "large" and r["B2_elem"] > 0)),
    ("10_Medusa_검증용피해파일", "medusa_v4_victims", "실제 검증용 피해 파일 (팀 판별 모듈 사용)",
     lambda: pick("medusa_v4_victims", lambda r: r["E_frag"] - r["B2_elem"], lambda r: r["E_frag"] > r["B2_elem"])),
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--originals", required=True)
    parser.add_argument("--victims", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    originals = {p.name: p for p in Path(args.originals).glob("*.hwpx")}
    AVAILABLE.update(originals)
    # --victims 는 sim_<실행 이름> 폴더 하나, 또는 그런 폴더들이 든 dataset 폴더. victims[(실행 이름, 원본 이름)] = 피해 문서
    given_folder = Path(args.victims)
    folders = [given_folder] if (given_folder / "labels").is_dir() else sorted(given_folder.glob("sim_*"))
    victims = {}
    by_sha = {hashlib.sha256(p.read_bytes()).hexdigest(): p.name for p in originals.values()}
    for folder in folders:
        run_name = folder.name.replace("sim_", "", 1)
        for label in (folder / "labels").glob("*.json"):
            meta = json.loads(label.read_text(encoding="utf-8"))
            sha = meta.get("source_sha256") or meta.get("original_sha256")              # 팀 라벨은 original_*
            name = by_sha.get(sha) or (meta.get("original_file") if meta.get("original_file") in originals else None)
            if name and (folder / (label.stem + ".hwpx")).is_file():
                victims[(run_name, name)] = folder / (label.stem + ".hwpx")
    patterns = {name: (pattern, params) for name, _, pattern, params, _ in F.RUNS}
    template = rebuild.load_template(X.TEMPLATE)
    out_root = Path(args.out)
    checklist = []
    for folder, run, why, chooser in CASES:
        name = chooser()
        if name is None:
            checklist.append({"사례": folder, "문서": "(해당 문서 없음)", "선정 기준": why})
            continue
        raw = originals[name].read_bytes()
        base_run = run[:-len("_victims")] if run.endswith("_victims") else run
        victim = victims.get((base_run, name))
        if run.endswith("_victims") and victim is None:
            checklist.append({"사례": folder, "문서": "(피해 문서 없음: --victims 에 dataset 폴더를 주세요)", "선정 기준": why})
            continue
        if victim is not None:                  # 시뮬레이터 피해 문서가 있으면 그것을 쓴다 (판별도 도구가 스스로 한다)
            damaged = victim.read_bytes()
            detector.identify, given = F.REAL_IDENTIFY, None
            run = base_run
        else:
            pattern, params = patterns[run]
            ranges = F.get_pattern(pattern)(len(raw), params)
            buffer = bytearray(raw)
            for s, e in ranges:
                buffer[s:e] = bytes([F.FILL]) * (e - s)
            damaged = bytes(buffer)
            info = {"family": run, "ranges": list(ranges), "content_end": len(damaged), "mode": run, "note": ""}
            detector.identify, given = (lambda data, _info=info: _info), list(ranges)
        result = engine.recover(damaged, damage_ranges=given)
        detector.identify = F.REAL_IDENTIFY
        target = out_root / folder
        target.mkdir(parents=True, exist_ok=True)
        (target / "1_원본.hwpx").write_bytes(raw)
        (target / "2_손상본.hwpx").write_bytes(damaged)
        (target / "3_기존_추출.txt").write_text("\n".join(result["base"]["text"]), encoding="utf-8")
        lines = ["[Complete / Partial : 기존 방식과 목차 보조로 건진 본문]"]
        for sec_name, sec in result["sections"].items():
            lines.append(f"--- {sec_name} ({sec['grade']}, 출처 {sec['origin']}, CRC {'확인' if sec['crc_verified'] else '미확인'})")
            if sec["payload"]:
                lines += X.truth_elements(sec["payload"]) if sec["grade"] == engine.COMPLETE else X.prefix_elements(sec["payload"])
            lines.append(f"[Resync : 손상 뒤에서 확정된 요소 {len(sec['resync_elements'])}개]")
            lines += sec["resync_elements"]
            lines.append(f"[Fragment : 문자 조각 {len(sec['resync_fragments'])}개]")
            lines += sec["resync_fragments"]
        orphan = result["orphan"]["elements"] + result["orphan"]["fragments"]
        if orphan:
            lines += [f"[Fragment : 소속을 모르는 블록에서 나온 조각 {len(orphan)}개]"] + orphan
        if result["preview"]:
            lines += ["[미리보기 텍스트 (CRC 확인)]", result["preview"]["text"]]
        (target / "4_개선_추출.txt").write_text("\n".join(lines), encoding="utf-8")
        reports = {}
        for mode, file_name in (("strict", "5_재조립_strict.hwpx"), ("extended", "6_재조립_extended.hwpx")):
            built, report = rebuild.rebuild(result, template, mode)
            (target / file_name).write_bytes(built)
            reports[mode] = report
        summary = {"문서": name, "실행": run, "선정 기준": why, "크기": len(raw),
                   "목차": result["cd"], "실패": result["failures"][:30], "재조립": reports}
        (target / "보고서.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
        strict = reports["strict"]
        checklist.append({"사례": folder, "문서": name, "선정 기준": why,
                          "본문 출처": "피해 문서" if strict["body_from_document"] else ("미리보기" if strict["preview_used"] else "없음"),
                          "header.xml 출처": "피해 문서" if strict["header_from_document"] else "틀(서식 유실)",
                          "넣은 이미지": strict["images_included"], "끊긴 이미지 참조": len(strict["dangling_image_refs"]),
                          "고친 서식 참조": strict["style_refs_fixed"],
                          "strict 열림(직접 기입)": "", "extended 열림(직접 기입)": "", "메모(직접 기입)": ""})
        print(f"{folder}: {name[:40]} ({len(raw):,} B)")
    fields = ["사례", "문서", "선정 기준", "본문 출처", "header.xml 출처", "넣은 이미지", "끊긴 이미지 참조", "고친 서식 참조",
              "strict 열림(직접 기입)", "extended 열림(직접 기입)", "메모(직접 기입)"]
    out_root.mkdir(parents=True, exist_ok=True)
    if all(row["문서"].startswith("(") for row in checklist):
        print("고를 문서가 없습니다. results/evaluation/engine 의 docs_*.csv 가 지금 원본 폴더로 잰 것인지 확인하세요 "
              "(python run_all.py 를 먼저 돌리면 docs_<실행>_victims.csv 가 생깁니다).")
    with (out_root / "열람_체크리스트.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(checklist)
    return 0


if __name__ == "__main__":
    sys.exit(main())
