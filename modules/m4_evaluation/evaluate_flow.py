"""
evaluate_flow.py — 문자 조각의 길이 분포와, 부록 '이은 글'의 줄바꿈 추정이 얼마나 맞는지 잰다 (M4)

손상은 evaluate_engine.py 와 같은 무해 재현(팀 패턴 구간을 0xA5 로 덮음)이다. 원본은 채점에만 쓴다.

1. 조각 길이      재동기화로 얻은 조각(요소 포함)의 길이 분포. "읽을 만한 길이"의 비율을 본다.
2. 줄바꿈 추정    이은 글에서 이웃한 두 조각을 '같은 문단으로 이었는지 / 문단을 나눴는지' 를 원본의 문단(hp:p)과 대조한다.
                 FLOW_PARAGRAPH_GAP 값을 바꿔 가며 정확도를 비교한다. (원본에서 자리를 찾은 조각 쌍만 센다)

실행:  python3 modules/m4_evaluation/evaluate_flow.py --originals <폴더> [--run rhysida,royal] [--jobs 4]
출력:  results/evaluation/engine/flow_fragments.csv, flow_threshold.csv
"""
import argparse
import csv
import io
import statistics
import sys
import zipfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[2]
for folder in ("common", "m2_detector", "m3_recovery", "m4_evaluation"):
    sys.path.insert(0, str(ROOT / "modules" / folder))
sys.path.insert(0, str(ROOT / "modules"))
import detector                         # noqa: E402
import engine                           # noqa: E402
import evaluate_family_deflate as F     # noqa: E402

OUT_DIR = ROOT / "results" / "evaluation" / "engine"
THRESHOLDS = (40, 80, 120, 200, 400, 1000)
SEARCH_WINDOW = 600


def truth_paragraphs(xml):
    """본문 XML → [(hp:t 글자열, 그 글자가 속한 가장 안쪽 문단 번호)]"""
    out, stack, counter = [], [], 0
    for event, element in ElementTree.iterparse(io.BytesIO(xml), events=("start", "end")):
        if element.tag.endswith("}p"):
            if event == "start":
                counter += 1
                stack.append(counter)
            else:
                stack.pop()
        elif event == "end" and element.tag.endswith("}t"):
            text = "".join(element.itertext())
            if text:
                out.append((text, stack[-1] if stack else 0))
    return out


def locate(pieces, truth):
    """조각을 원본 글자 요소에 차례로 대응시킨다. 반환: 조각마다 문단 번호 (못 찾으면 None)"""
    found, cursor = [], 0
    for piece in pieces:
        key, hit = piece.strip(), None
        for index in range(cursor, min(len(truth), cursor + SEARCH_WINDOW)):
            if key and key in truth[index][0]:
                hit = index
                break
        if hit is None:
            found.append(None)
        else:
            found.append(truth[hit][1])
            cursor = hit
    return found


def evaluate_document(task):
    run, path, ranges = task
    raw = Path(path).read_bytes()
    buffer = bytearray(raw)
    for s, e in ranges:
        buffer[s:e] = bytes([F.FILL]) * (e - s)
    damaged = bytes(buffer)
    info = {"family": run, "ranges": list(ranges), "content_end": len(damaged), "mode": run, "note": "",
            "confidence": "", "full": False, "candidates": None}
    detector.identify = lambda data, _i=info: _i
    try:
        result = engine.recover(damaged, damage_ranges=list(ranges), keep_bytes=True)
    finally:
        detector.identify = F.REAL_IDENTIFY
    lengths, paragraphs, holes, chars = [], [], 0, 0
    votes = {t: [0, 0, 0, 0] for t in THRESHOLDS}        # 이은 쌍, 그중 같은 문단, 나눈 쌍, 그중 다른 문단
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        xml_of = {n: archive.read(n) for n in archive.namelist() if F.SECTION.match(n)}
    for name, section in result["sections"].items():
        if not section["resync_flow"]:
            continue
        lengths += [len(t) for t in section["resync_elements"] + section["resync_fragments"]]
        paragraphs += [len(p) for p in section["resync_flow"]]
        holes += sum(p.count(engine.HOLE) for p in section["resync_flow"])
        chars += sum(len(p) for p in section["resync_flow"])
        truth = truth_paragraphs(xml_of[name]) if name in xml_of else []
        segments = [s for s in (section["report"] or {}).get("segments", [])
                    if s.get("out") is not None and s.get("kind") != "prefix"]
        keep = engine.FLOW_PARAGRAPH_GAP
        for threshold in THRESHOLDS:
            engine.FLOW_PARAGRAPH_GAP = threshold
            for segment in segments:
                structure = engine.flow_structure(segment["out"], segment["known"])
                flat = [body for paragraph in structure for _, body in paragraph]
                where = locate(flat, truth)
                index = 0
                for number, paragraph in enumerate(structure):
                    for position in range(len(paragraph)):
                        if index > 0 and where[index] is not None and where[index - 1] is not None:
                            same = where[index] == where[index - 1]
                            if position > 0:                      # 같은 문단으로 이은 쌍
                                votes[threshold][0] += 1
                                votes[threshold][1] += same
                            elif number > 0:                      # 문단을 나눈 쌍
                                votes[threshold][2] += 1
                                votes[threshold][3] += not same
                        index += 1
        engine.FLOW_PARAGRAPH_GAP = keep
    return run, Path(path).name, lengths, paragraphs, holes, chars, votes


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--originals", required=True)
    parser.add_argument("--run", default="")
    parser.add_argument("--jobs", type=int, default=2)
    args = parser.parse_args()
    originals = sorted(Path(args.originals).glob("*.hwpx"))
    wanted = [n for n in args.run.split(",") if n]
    tasks = []
    for name, _label, pattern, params, _ in F.RUNS:
        if wanted and name not in wanted:
            continue
        function = F.get_pattern(pattern)
        tasks += [(name, str(p), function(p.stat().st_size, params)) for p in originals]
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        results = list(pool.map(evaluate_document, tasks, chunksize=8))
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    rows, total_votes = [], {t: [0, 0, 0, 0] for t in THRESHOLDS}
    runs = list(dict.fromkeys(r[0] for r in results)) + ["(전체)"]
    for run in runs:
        subset = [r for r in results if (run == "(전체)" or r[0] == run) and r[2]]
        if not subset:
            continue
        lengths = [n for r in subset for n in r[2]]
        paragraphs = [n for r in subset for n in r[3]]
        chars = sum(lengths)
        rows.append({
            "run": run, "documents_with_fragments": len(subset), "fragments": len(lengths), "fragment_chars": chars,
            "fragment_median_len": statistics.median(lengths), "fragment_mean_len": round(chars / len(lengths), 1),
            "chars_in_fragments_10plus_pct": round(sum(n for n in lengths if n >= 10) / chars * 100, 1),
            "chars_in_fragments_20plus_pct": round(sum(n for n in lengths if n >= 20) / chars * 100, 1),
            "flow_paragraphs": len(paragraphs), "flow_paragraph_median_len": statistics.median(paragraphs),
            "flow_chars_in_paragraphs_40plus_pct": round(sum(n for n in paragraphs if n >= 40) / sum(paragraphs) * 100, 1),
            "holes_per_100_chars": round(sum(r[4] for r in subset) / max(1, sum(r[5] for r in subset)) * 100, 2)})
        if run == "(전체)":
            for r in subset:
                for t in THRESHOLDS:
                    for i in range(4):
                        total_votes[t][i] += r[6][t][i]
    if not rows:
        print("조각이 나온 문서가 없습니다. 결과 파일은 쓰지 않았습니다.")
        return 0
    with (OUT_DIR / "flow_fragments.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    threshold_rows = []
    for t in THRESHOLDS:
        joined, joined_ok, broken, broken_ok = total_votes[t]
        threshold_rows.append({
            "paragraph_gap_bytes": t, "joined_pairs": joined,
            "joined_same_paragraph_pct": round(joined_ok / joined * 100, 1) if joined else "",
            "broken_pairs": broken, "broken_different_paragraph_pct": round(broken_ok / broken * 100, 1) if broken else "",
            "overall_pct": round((joined_ok + broken_ok) / (joined + broken) * 100, 1) if joined + broken else ""})
    with (OUT_DIR / "flow_threshold.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(threshold_rows[0].keys()))
        writer.writeheader()
        writer.writerows(threshold_rows)
    for row in rows:
        print(row)
    for row in threshold_rows:
        print(row)
    return 0


if __name__ == "__main__":
    sys.exit(main())
