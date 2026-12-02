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

실행:  python modules/m4_evaluation/evaluate.py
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
    label = json.loads((VICTIMS / "labels" / f"{victim_path.stem}.json").read_text(encoding="utf-8"))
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
    matched = {"standard_zip": 0, "intact_only": 0, "proposed": 0}
    wrong = 0
    for item in result["items"]:
        if item["name"] not in truth_text:
            continue
        recovered = "\n".join(section_text(item["payload"]))
        same = common_prefix_length(recovered, truth_text[item["name"]])
        wrong += len(recovered) - same                   # 원본과 다른 글자 (0 이어야 한다)
        matched["proposed"] += same
        if item["status"] == "complete":
            matched["intact_only"] += same
    for name, recovered in standard_zip_sections(victim).items():
        matched["standard_zip"] += common_prefix_length(recovered, truth_text.get(name, ""))

    complete = [i for i in result["items"] if i["status"] == "complete"]
    images_ok = sum(1 for i in complete if i["name"].lower().endswith(IMAGE_EXT))

    def rate(part, whole):
        return round(part / whole, 4) if whole else ""

    return {
        "file": victim_path.name,
        "original_size": label["original_size"],
        "interval": label["interval"],
        "text_chars": total_chars,
        "text_standard_zip": rate(matched["standard_zip"], total_chars),
        "text_intact_only": rate(matched["intact_only"], total_chars),
        "text_proposed": rate(matched["proposed"], total_chars),
        "wrong_chars": wrong,
        "parser_gap": parser_gap,
        "entries": len(infos),
        "entries_complete": rate(len(complete), len(infos)),
        "images": total_images,
        "images_complete": rate(images_ok, total_images),
        "preview_chars": len(result["preview"] or ""),
    }


def mean(values):
    values = [v for v in values if v != ""]
    return sum(values) / len(values) if values else 0.0


def main():
    victims = sorted(VICTIMS.glob("*.hwpx"))
    if not victims:
        print("피해 문서가 없습니다. 먼저 simulator.py 를 실행하세요.")
        return 1
    rows = []
    for index, path in enumerate(victims, 1):
        rows.append(evaluate_one(path))
        if index % 20 == 0:
            print(f"  채점 {index}/{len(victims)}")

    out_dir = ROOT / "results" / "evaluation"
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / "evaluation.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    print(f"\n피해 문서 {len(rows)}개 채점 (비율은 문서별 값의 평균)")
    print(f"{'간격':>6} {'문서':>4} | {'본문 복원율':^34} | {'엔트리':>7} {'이미지':>7}")
    print(f"{'':>6} {'':>4} | {'일반 ZIP':>9} {'온전한 것만':>9} {'제안 방식':>9} | {'복구율':>7} {'복구율':>7}")
    for interval in sorted({r["interval"] for r in rows}):
        group = [r for r in rows if r["interval"] == interval]
        print(f"{'I=' + str(interval):>6} {len(group):>5} | "
              f"{mean([r['text_standard_zip'] for r in group]):>11.1%} "
              f"{mean([r['text_intact_only'] for r in group]):>13.1%} "
              f"{mean([r['text_proposed'] for r in group]):>12.1%} | "
              f"{mean([r['entries_complete'] for r in group]):>9.1%} "
              f"{mean([r['images_complete'] for r in group]):>9.1%}")
    print(f"원본과 다른 글자(0 이어야 함): {sum(r['wrong_chars'] for r in rows)}")
    print(f"파서 점검 - 다른 파서와 글자 수가 다른 문서: {sum(1 for r in rows if r['parser_gap'])}개")
    print(f"본문이 없는 원본(복원율 계산에서 제외): {sum(1 for r in rows if r['text_chars'] == 0)}개")
    print(f"→ {csv_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())