"""
evaluate.py — 복구 성능 채점 (M4)

피해 문서에서 추출한 결과를 원본과 비교한다. 원본과 라벨은 여기(채점)에서만 본다.

    본문 복원율   = 원본 본문과 일치하는 글자 수 / 원본 본문 글자 수   (section 별로 앞에서부터 비교)
    엔트리 복구율 = 온전히 건진 엔트리 수 / 원본 엔트리 수
    이미지 복구율 = 온전히 건진 이미지 수 / 원본 이미지 수

비교 방식 세 가지의 본문 복원율을 같이 낸다.
    일반 ZIP 열기    피해 문서를 보통의 ZIP 으로 열어 본다 (압축 프로그램이 하는 방식)
    온전한 엔트리만  CRC 가 맞는 엔트리만 쓴다 (White Phoenix 방식)
    제안 방식        온전한 엔트리 + 부분손상 엔트리의 앞부분

패밀리 판별도 같이 채점한다 (정답은 라벨).
    판별 정확도   = 라벨의 패밀리와 판별한 패밀리가 같은 문서 수 / 문서 수
    구간 결과     일치: 판별한 암호화 구간이 실제와 같음
                  안전: 실제 구간을 모두 포함하지만 더 넓게 잡음 (복구량은 줄지만 암호문을 본문으로 내지 않음)
                  위험: 실제로 암호화된 구간을 놓침
                  모름: 구간을 정하지 못해 CRC 가 맞는 엔트리만 건짐

실행:  python modules/m4_evaluation/evaluate.py              dataset/sim_* 전부
       python modules/m4_evaluation/evaluate.py --run royal   한 실행만
"""
import csv
import io
import json
import re
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[2]
for folder in ("common", "m2_detector", "m3_recovery"):
    sys.path.insert(0, str(ROOT / "modules" / folder))
from extractor import extract, section_text, SECTION      # noqa: E402

ORIGINALS = ROOT / "dataset" / "originals"
VICTIMS = ROOT / "dataset" / "sim_medusa_v4"
RANGE_RESULTS = ("일치", "안전", "위험", "모름")


def merged(ranges, limit):
    """구간을 limit 안으로 자르고 겹치거나 맞닿은 것을 합친다 (비교용)"""
    out = []
    for start, end in sorted((int(s), min(int(e), limit)) for s, e in ranges):
        if start >= end:
            continue
        if out and start <= out[-1][1]:
            out[-1][1] = max(out[-1][1], end)
        else:
            out.append([start, end])
    return out


def compare_ranges(found, truth, size):
    """판별한 구간과 라벨의 실제 구간 비교 → RANGE_RESULTS 중 하나"""
    if found is None:
        return "모름"
    found, truth = merged(found, size), merged(truth, size)
    if found == truth:
        return "일치"
    covered = all(any(fs <= ts and te <= fe for fs, fe in found) for ts, te in truth)
    return "안전" if covered else "위험"
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff")


def common_prefix_length(a, b):
    """두 문자열이 앞에서부터 몇 글자 같은가"""
    limit = min(len(a), len(b))
    if a[:limit] == b[:limit]:
        return limit
    low, high = 0, limit                 # 이분 탐색
    while low < high:
        mid = (low + high + 1) // 2
        if a[:mid] == b[:mid]:
            low = mid
        else:
            high = mid - 1
    return low


def independent_char_count(xml_bytes):
    """다른 파서(ElementTree)로 센 본문 글자 수. 우리 section_text 가 빠뜨린 글자가 없는지 점검하는 용도."""
    root = ElementTree.fromstring(xml_bytes)
    text = "".join("".join(el.itertext()) for el in root.iter() if el.tag.endswith("}t"))
    return len(re.sub(r"\s", "", text))


def standard_zip_sections(victim):
    """피해 문서를 일반 ZIP 으로 열어 section 을 읽어 본다. 못 열면 빈 dict."""
    found = {}
    try:
        with zipfile.ZipFile(io.BytesIO(victim)) as archive:
            for name in archive.namelist():
                if SECTION.match(name):
                    try:
                        found[name] = "\n".join(section_text(archive.read(name)))
                    except Exception:
                        pass
    except Exception:
        pass
    return found


def evaluate_one(victim_path):
    label = json.loads((victim_path.parent / "labels" / f"{victim_path.stem}.json").read_text(encoding="utf-8"))
    original_path = ORIGINALS / label["original_file"]

    # 정답: 원본에서 읽은 것
    truth_text, parser_gap = {}, 0
    with zipfile.ZipFile(original_path) as archive:
        infos = [info for info in archive.infolist() if not info.is_dir()]
        for info in infos:
            if SECTION.match(info.filename):
                xml = archive.read(info)
                truth_text[info.filename] = "\n".join(section_text(xml))
                ours = len(re.sub(r"\s", "", truth_text[info.filename]))
                parser_gap += abs(ours - independent_char_count(xml))
    total_chars = sum(len(t) for t in truth_text.values())
    total_images = sum(1 for info in infos if info.filename.lower().endswith(IMAGE_EXT))

    # 복구: 피해 문서만 보고 얻은 것
    victim = victim_path.read_bytes()
    result = extract(victim)
    matched = {"standard_zip": 0, "intact_only": 0, "proposed": 0, "closed_only": 0}
    wrong = 0
    tail_sections = 0                                    # 잘린 끝 조각을 얻은 section 수
    for item in result["items"]:
        if item["name"] not in truth_text:
            continue
        recovered = "\n".join(section_text(item["payload"], keep_tail=True))
        same = common_prefix_length(recovered, truth_text[item["name"]])
        wrong += len(recovered) - same                   # 원본과 다른 글자 (0 이어야 한다)
        matched["proposed"] += same
        closed = "\n".join(section_text(item["payload"], keep_tail=False))     # 이전 방식: 닫힌 <hp:t> 만
        matched["closed_only"] += common_prefix_length(closed, truth_text[item["name"]])
        tail_sections += len(recovered) > len(closed)
        if item["status"] == "complete":
            matched["intact_only"] += same
    for name, recovered in standard_zip_sections(victim).items():
        matched["standard_zip"] += common_prefix_length(recovered, truth_text.get(name, ""))

    complete = [i for i in result["items"] if i["status"] == "complete"]
    images_ok = sum(1 for i in complete if i["name"].lower().endswith(IMAGE_EXT))

    def rate(part, whole):
        return round(part / whole, 4) if whole else ""

    info = result["judged"]["footer"] or {}
    family = label.get("family", "medusa")
    return {
        "file": victim_path.name,
        "run": label.get("run", victim_path.parent.name[len("sim_"):]),
        "family": family,
        "family_found": info.get("family", "clean"),
        "family_ok": info.get("family") == family,
        "mode_found": info.get("mode", ""),
        "confidence": info.get("confidence", ""),
        "ranges_result": compare_ranges(info.get("ranges"), label["encrypted_ranges"], label["original_size"]),
        "full": label.get("full", label["encrypted_bytes"] == label["original_size"]),
        "original_size": label["original_size"],
        "interval": label.get("interval", ""),
        "text_chars": total_chars,
        "text_standard_zip": rate(matched["standard_zip"], total_chars),
        "text_intact_only": rate(matched["intact_only"], total_chars),
        "text_proposed": rate(matched["proposed"], total_chars),
        "text_closed_only": rate(matched["closed_only"], total_chars),
        "tail_chars": matched["proposed"] - matched["closed_only"],
        "tail_sections": tail_sections,
        "wrong_chars": wrong,
        "parser_gap": parser_gap,
        "entries": len(infos),
        "entries_complete": rate(len(complete), len(infos)),
        "images": total_images,
        "images_complete": rate(images_ok, total_images),
        "preview_chars": len(result["preview"] or ""),
        "directory_read": result["judged"]["directory"] is not None,
        "headerless": len(result["judged"]["headerless"]),
        "headerless_recovered": sum(1 for i in result["items"] if i["from_directory"]),
        "listed_lost": (result["judged"]["directory"]["total"] - len(result["items"])) if result["judged"]["directory"] else "",
    }


def mean(values):
    values = [v for v in values if v != ""]
    return sum(values) / len(values) if values else 0.0


def run_folders(wanted=None):
    """dataset/sim_* 폴더 중 피해 문서가 있는 것: [(실행 이름, 폴더)]"""
    found = []
    for folder in sorted((ROOT / "dataset").glob("sim_*")):
        name = folder.name[len("sim_"):]
        if (wanted is None or name in wanted) and any(folder.glob("*.hwpx")):
            found.append((name, folder))
    return found


def main():
    wanted = sys.argv[2].split(",") if len(sys.argv) > 2 and sys.argv[1] == "--run" else None
    folders = run_folders(wanted)
    if not folders:
        print("피해 문서가 없습니다. 먼저 simulator.py 를 실행하세요.")
        return 1
    rows = []
    for name, folder in folders:
        victims = sorted(folder.glob("*.hwpx"))
        for index, path in enumerate(victims, 1):
            rows.append(evaluate_one(path))
            if index % 20 == 0:
                print(f"  [{name}] 채점 {index}/{len(victims)}")

    out_dir = ROOT / "results" / "evaluation"
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / "evaluation.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    print(f"\n피해 문서 {len(rows)}개 채점 (비율은 문서별 값의 평균)")
    print(f"{'실행':<14} {'문서':>4} {'판별':>6} {'전체암호화':>5} | 구간: 일치/안전/위험/모름 | "
          f"{'일반 ZIP':>8} {'온전한 것만':>8} {'제안 방식':>8} | {'엔트리':>6} {'이미지':>6}")
    for name, _ in folders:
        group = [r for r in rows if r["run"] == name]
        ranges = "/".join(str(sum(1 for r in group if r["ranges_result"] == k)) for k in RANGE_RESULTS)
        print(f"{name:<14} {len(group):>5} {mean([r['family_ok'] for r in group]):>7.0%} "
              f"{sum(1 for r in group if r['full']):>8} | {ranges:^25} | "
              f"{mean([r['text_standard_zip'] for r in group]):>9.1%} "
              f"{mean([r['text_intact_only'] for r in group]):>11.1%} "
              f"{mean([r['text_proposed'] for r in group]):>10.1%} | "
              f"{mean([r['entries_complete'] for r in group]):>7.1%} "
              f"{mean([r['images_complete'] for r in group]):>7.1%}")
    print(f"원본과 다른 글자(0 이어야 함): {sum(r['wrong_chars'] for r in rows)}")
    print(f"파서 점검 - 다른 파서와 글자 수가 다른 문서: {sum(1 for r in rows if r['parser_gap'])}개")
    print(f"본문이 없는 원본(복원율 계산에서 제외): {sum(1 for r in rows if r['text_chars'] == 0)}개")
    print(f"→ {csv_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
