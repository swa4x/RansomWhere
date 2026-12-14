"""
evaluate_probe.py — 손상 구간 자체 계산(damage_probe) 평가 (M4)

같은 손상본을 세 가지 방식으로 복구해 비교한다. 원본은 채점에만 쓴다.
    given   손상 구간을 알고 있음 (무해 재현: 패턴이 준 구간 / 검증용 피해 파일: 팀 판별 모듈 identify 가 정한 구간)
    probe   구간을 알려 주지 않음 → 로컬 헤더 + 목차 + 엔트리 내부 탐색으로 스스로 계산
    none    구간을 알려 주지 않고 계산도 하지 않음 → CRC 가 맞는 엔트리만

손상은 무해 재현이다(팀 패턴이 주는 구간을 덮어씀). 암호화는 하지 않는다.
    --fill random  문서 이름으로 고정한 난수 바이트로 덮는다 (기본. 암호문처럼 규칙이 없어 탐색이 더 어렵다)
    --fill a5      0xA5 로 덮는다 (지난 실험과 같은 방식)

실행:  python3 modules/m4_evaluation/evaluate_probe.py --originals <폴더> [--run rhysida,akira] [--jobs 4]
       python3 modules/m4_evaluation/evaluate_probe.py --originals <폴더> --victims dataset/sim_<실행 이름>   (팀 시뮬레이터가 만든 피해 문서 폴더, 하나씩)
출력:  results/evaluation/probe/docs_<실행>.csv, probe_summary.csv
"""
import argparse
import csv
import hashlib
import io
import json
import random
import sys
import time
import zipfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[2]
for folder in ("common", "m2_detector", "m3_recovery", "m4_evaluation"):
    sys.path.insert(0, str(ROOT / "modules" / folder))
sys.path.insert(0, str(ROOT / "modules"))
import detector                                                    # noqa: E402
import evaluate_family_deflate as F                                # noqa: E402
import engine                                                      # noqa: E402
import rebuild                                                     # noqa: E402

OUT_DIR = ROOT / "results" / "evaluation" / "probe"
TEMPLATE = ROOT / "modules" / "m3_recovery" / "blank_template.hwpx"
MODES = ("given", "probe", "none")
FIELDS = (["run", "source", "fill", "file", "size", "size_group", "truth_chars"]
          + [f"{m}_{k}" for m in MODES for k in ("elem", "frag", "elem_wrong", "frag_wrong", "ms")]
          + ["ranges_source", "entries_clean", "entries_probed", "entries_unknown", "end_tail_anchor",
             "end_block_header", "end_block_header_unverified", "end_entry_end",
             "section_true_bytes", "section_missed_bytes", "section_over_bytes", "sections_with_miss",
             "sections_not_found", "rebuild_zip", "rebuild_xml", "rebuild_body", "rebuild_text", "rebuild_false", "error"])


def score(result, sections):
    """복구 결과 → (요소 일치 글자, 조각 일치 글자, 원본에 없는 요소 글자, 원본 어디에도 없는 조각 글자)"""
    elem = frag = elem_wrong = frag_wrong = 0
    for section in sections:
        truth = F.truth_elements(section["xml"])
        got = result["sections"].get(section["name"])
        if got is None:
            continue
        elems = []
        if got["payload"]:
            elems = F.truth_elements(got["payload"]) if got["grade"] == engine.COMPLETE else F.prefix_elements(got["payload"])
        elems += got["resync_elements"]
        elem += F.aligned_chars(elems, truth) if truth else 0
        elem_wrong += sum(len(t) * n for t, n in (Counter(elems) - Counter(truth)).items())
        joined = "\x00".join(truth)
        for text in got["resync_fragments"]:
            if text in joined:
                frag += len(text)
            elif text.encode() not in section["xml"]:
                frag_wrong += len(text)
    return elem, frag, elem_wrong, frag_wrong


def evaluate_document(task):
    run, source, fill, original_path, victim_path, ranges = task
    original_path = Path(original_path)
    row = dict.fromkeys(FIELDS, "")
    row.update(run=run, source=source, fill=fill, file=original_path.name)
    real_identify = F.REAL_IDENTIFY
    try:
        raw = original_path.read_bytes()
        sections = []
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            for info in archive.infolist():
                if F.SECTION.match(info.filename):
                    start = info.header_offset + 30 + len(info.filename.encode()) + \
                        int.from_bytes(raw[info.header_offset + 28:info.header_offset + 30], "little")
                    sections.append({"name": info.filename, "xml": archive.read(info), "start": start,
                                     "end": start + info.compress_size})
        truth_chars = sum(len(t) for s in sections for t in F.truth_elements(s["xml"]))
        row.update(size=len(raw), size_group="1MiB 미만" if len(raw) < F.MIB else "1MiB 이상", truth_chars=truth_chars)
        ranges = [tuple(r) for r in ranges]
        if victim_path:
            damaged = Path(victim_path).read_bytes()
            info = real_identify(damaged)
            ranges = [tuple(r) for r in (info or {}).get("ranges") or []]
        else:
            buffer = bytearray(raw)
            rng = random.Random(hashlib.sha256(original_path.name.encode()).digest())
            for s, e in ranges:
                buffer[s:e] = rng.randbytes(e - s) if fill == "random" else bytes([F.FILL]) * (e - s)
            damaged = bytes(buffer)
            info = {"family": run, "ranges": list(ranges), "content_end": len(damaged), "mode": run, "note": ""}
        results = {}
        for mode in MODES:
            detector.identify = (lambda data, _i=info: _i) if mode == "given" else (lambda data: None)
            t0 = time.perf_counter()
            if mode == "given":
                results[mode] = engine.recover(damaged, damage_ranges=list(ranges) or None, use_probe=False)
            else:
                results[mode] = engine.recover(damaged, use_probe=mode == "probe")
            ms = round((time.perf_counter() - t0) * 1000, 1)
            elem, frag, elem_wrong, frag_wrong = score(results[mode], sections)
            row.update({f"{mode}_elem": elem, f"{mode}_frag": frag, f"{mode}_elem_wrong": elem_wrong,
                        f"{mode}_frag_wrong": frag_wrong, f"{mode}_ms": ms})
        detector.identify = real_identify
        probed = results["probe"]
        report = probed["probe"] or {"counts": {}, "entries": []}
        ends = Counter(kind for e in report["entries"] for kind in e.get("end_by", []))
        row.update(ranges_source=probed["ranges_source"], entries_clean=report["counts"].get("clean", 0),
                   entries_probed=report["counts"].get("probed", 0), entries_unknown=report["counts"].get("unknown", 0),
                   end_tail_anchor=ends["tail_anchor"], end_block_header=ends["block_header"],
                   end_block_header_unverified=ends["block_header_unverified"], end_entry_end=ends["entry_end"])
        true_bytes = missed = over = with_miss = 0
        estimate = probed["ranges"]
        size = min(len(raw), len(damaged))
        found_names = {e["name"] for e in report["entries"]}
        not_found = 0
        for section in sections:                                   # 본문 엔트리 안에서 구간이 얼마나 맞았나
            if section["name"] not in found_names:                 # 헤더도 목차도 잃어 엔트리 자체를 못 찾음 (아무것도 내놓지 않음)
                not_found += 1
                continue
            a, b = section["start"], min(section["end"], size)
            changed = bytearray(b - a)
            for s, e in ranges:
                for i in range(max(s, a), min(e, b)):
                    if damaged[i] != raw[i]:
                        changed[i - a] = 1
            marked = bytearray(b - a)
            for s, e in estimate:
                lo, hi = max(s, a), min(e, b)
                if hi > lo:
                    marked[lo - a:hi - a] = b"\x01" * (hi - lo)
            miss = sum(1 for c, m in zip(changed, marked) if c and not m)
            true_bytes += changed.count(1)
            missed += miss
            over += sum(1 for c, m in zip(changed, marked) if m and not c)
            with_miss += miss > 0
        row.update(section_true_bytes=true_bytes, section_missed_bytes=missed, section_over_bytes=over,
                   sections_with_miss=with_miss, sections_not_found=not_found)
        built, rep = rebuild.rebuild(probed, rebuild.load_template(TEMPLATE), "strict")
        ok_xml = 1
        with zipfile.ZipFile(io.BytesIO(built)) as archive:
            ok_zip = int(archive.testzip() is None)
            for name in archive.namelist():
                if name.lower().endswith((".xml", ".hpf", ".rdf")):
                    try:
                        ElementTree.fromstring(archive.read(name))
                    except ElementTree.ParseError:
                        ok_xml = 0
        original, _generated = rebuild.document_text(built)
        truth_all = [t for s in sections for t in F.truth_elements(s["xml"])]
        row.update(rebuild_zip=ok_zip, rebuild_xml=ok_xml, rebuild_body=int(rep["body_from_document"]),
                   rebuild_text=F.aligned_chars(original, truth_all) if truth_all and rep["body_from_document"] else 0,
                   rebuild_false=sum(len(t) * n for t, n in (Counter(original) - Counter(truth_all)).items())
                   if rep["body_from_document"] else 0)
    except Exception as error:                                     # 한 문서의 오류가 전체를 멈추지 않게
        detector.identify = real_identify
        row["error"] = f"{type(error).__name__}: {error}"
    return row


def summarize(run, rows):
    good = [r for r in rows if not r["error"]]
    text = [r for r in good if r["truth_chars"]]
    total = sum(r["truth_chars"] for r in text) or 1
    line = {"run": run, "documents": len(good), "errors": len(rows) - len(good)}
    for mode in MODES:
        line[f"{mode}_elem_pooled"] = round(sum(r[f"{mode}_elem"] for r in text) / total * 100, 2)
        line[f"{mode}_with_frag_pooled"] = round(sum(r[f"{mode}_elem"] + r[f"{mode}_frag"] for r in text) / total * 100, 2)
        line[f"{mode}_elem_wrong_chars"] = sum(r[f"{mode}_elem_wrong"] for r in good)
        line[f"{mode}_frag_wrong_chars"] = sum(r[f"{mode}_frag_wrong"] for r in good)
        line[f"{mode}_ms_mean"] = round(sum(r[f"{mode}_ms"] for r in good) / max(1, len(good)), 1)
    for key in ("section_true_bytes", "section_missed_bytes", "section_over_bytes", "sections_with_miss",
                "sections_not_found", "end_tail_anchor", "end_block_header", "end_block_header_unverified", "end_entry_end",
                "rebuild_body", "rebuild_false"):
        line[key] = sum(r[key] or 0 for r in good)
    line["rebuild_ok"] = sum(1 for r in good if r["rebuild_zip"] and r["rebuild_xml"])
    return line


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--originals", required=True)
    parser.add_argument("--victims", default=None)
    parser.add_argument("--run", default="")
    parser.add_argument("--fill", choices=("random", "a5"), default="random")
    parser.add_argument("--jobs", type=int, default=2)
    args = parser.parse_args()
    originals = sorted(Path(args.originals).glob("*.hwpx"))
    if not originals:
        print("원본이 없습니다:", args.originals)
        return 1
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    jobs = []
    if args.victims:
        by_sha = {hashlib.sha256(p.read_bytes()).hexdigest(): p for p in originals}
        tasks = []
        victims_name = Path(args.victims).name.replace("sim_", "", 1) + "_victims"
        for label in sorted((Path(args.victims) / "labels").glob("*.json")):
            meta = json.loads(label.read_text(encoding="utf-8"))
            src = (by_sha.get(meta.get("source_sha256") or meta.get("original_sha256"))    # 팀 라벨은 original_*
                   or next((p for p in originals if p.name == meta.get("original_file")), None))
            victim = Path(args.victims) / (label.stem + ".hwpx")
            if src and victim.is_file():
                tasks.append((victims_name, "검증용 피해 파일", "", str(src), str(victim), []))
        jobs.append((victims_name, tasks))
    else:
        wanted = [n for n in args.run.split(",") if n]
        for name, _label, pattern, params, _ in F.RUNS:
            if wanted and name not in wanted:
                continue
            function = F.get_pattern(pattern)
            jobs.append((name, [(name, "무해 재현", args.fill, str(p), None, function(p.stat().st_size, params))
                                for p in originals]))
    lines = []
    for name, tasks in jobs:
        with ProcessPoolExecutor(max_workers=args.jobs) as pool:
            rows = list(pool.map(evaluate_document, tasks))
        with (OUT_DIR / f"docs_{name}.csv").open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.DictWriter(handle, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        line = summarize(name, rows)
        lines.append(line)
        print(f"[{name}] 오류 {line['errors']} | 요소: given {line['given_elem_pooled']}% probe {line['probe_elem_pooled']}% "
              f"none {line['none_elem_pooled']}% | 조각 포함: given {line['given_with_frag_pooled']}% "
              f"probe {line['probe_with_frag_pooled']}% | probe 오추출 요소 {line['probe_elem_wrong_chars']}자 "
              f"조각 {line['probe_frag_wrong_chars']}자 | 놓친 손상 {line['section_missed_bytes']} B "
              f"(본문 {line['sections_with_miss']}개) | 못 찾은 본문 {line['sections_not_found']}개")
    summary = OUT_DIR / (f"probe_summary_{victims_name}.csv" if args.victims else "probe_summary.csv")
    with summary.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(lines[0].keys()))
        writer.writeheader()
        writer.writerows(lines)
    print("→", summary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
