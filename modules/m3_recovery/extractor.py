"""
extractor.py — 텍스트·이미지 추출 (M3)

판정 모듈(M2)의 결과를 받아 엔트리 내용을 꺼낸다. 원본·라벨·키는 보지 않는다.

    정상       전체를 꺼낸다 (CRC-32 로 확인된 것)                → complete
    부분손상   안전 길이까지만 꺼낸다. 암호문은 건드리지 않는다    → partial
    암호화     꺼낼 것이 없다

본문 텍스트는 Contents/section*.xml 의 <hp:t> 에서 뽑는다. 앞부분만 남은 XML 은
문법이 깨지는 곳까지 읽고, 그 전에 완전히 닫힌 <hp:t> 만 쓴다.

실행:
    python modules/m3_recovery/extractor.py <피해 문서>    한 파일 추출 → results/recovered/<이름>/
    python modules/m3_recovery/extractor.py                dataset/sim_medusa_v4 전체 요약
    python modules/m3_recovery/extractor.py --dir <폴더>    다른 폴더 전체 요약 (예: dataset/sim_royal)
"""
import csv
import re
import sys
from pathlib import Path
from xml.parsers import expat

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "modules" / "common"))
sys.path.insert(0, str(ROOT / "modules" / "m2_detector"))
from hwpx_core import inflate_prefix                     # noqa: E402
from detector import judge, NORMAL, PARTIAL              # noqa: E402

SECTION = re.compile(r"^Contents/section(\d+)\.xml$")
PREVIEW_TEXT = "Preview/PrvText.txt"
IMAGE_SIGNATURES = ((b"\x89PNG\r\n\x1a\n", "png"), (b"\xff\xd8\xff", "jpg"), (b"GIF8", "gif"), (b"BM", "bmp"))
INLINE_TEXT = {"tab": "\t", "lineBreak": "\n", "fwSpace": " ", "nbSpace": " "}   # <hp:t> 안의 특수 요소


# ---------------------------------------------------------------- 1. 엔트리 내용 꺼내기
def payload_of(data, entry):
    """엔트리의 내용. 부분손상이면 안전 길이까지만."""
    start = entry["data_offset"]
    body = data[start:start + entry["safe_length"]]
    if entry["method"] == 8:
        body, _, _ = inflate_prefix(body)
    return body


# ---------------------------------------------------------------- 2. 본문 텍스트
def section_text(xml_bytes):
    """section XML → 문단 목록. XML 이 중간에 끊겨 있어도 읽을 수 있는 데까지 읽는다."""
    paragraphs = []      # 완성된 문단들
    line = []            # 지금 문단에 모인 조각
    piece = []           # 지금 <hp:t> 안의 글자
    depth_in_t = [0]     # <hp:t> 안에 있으면 1 이상

    def local(name):
        return name.rsplit(":", 1)[-1]

    def start(name, attrs):
        tag = local(name)
        if depth_in_t[0]:
            depth_in_t[0] += 1
            piece.append(INLINE_TEXT.get(tag, ""))
        elif tag == "t":
            depth_in_t[0] = 1
            piece.clear()

    def end(name):
        tag = local(name)
        if depth_in_t[0]:
            depth_in_t[0] -= 1
            if depth_in_t[0] == 0:           # <hp:t> 가 완전히 닫혔을 때만 인정
                line.append("".join(piece))
        elif tag == "p" and line:            # 문단 끝
            paragraphs.append("".join(line))
            line.clear()

    def chars(text):
        if depth_in_t[0]:
            piece.append(text)

    parser = expat.ParserCreate()
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = chars
    try:
        parser.Parse(xml_bytes, True)
    except expat.ExpatError:
        pass                                 # 끊긴 지점. 여기까지 모은 것만 쓴다
    if line:
        paragraphs.append("".join(line))     # 끊긴 문단에서 이미 닫힌 조각
    return [p for p in paragraphs if p.strip()]


def decode_preview(raw):
    for encoding in ("utf-8-sig", "utf-16"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            pass
    return raw.decode("utf-8", errors="ignore")


def image_kind(payload):
    for signature, kind in IMAGE_SIGNATURES:
        if payload.startswith(signature):
            return kind
    return None


# ---------------------------------------------------------------- 3. 한 문서 추출
def extract(data):
    """피해 문서 바이트 → 추출 결과 dict.

        judged     판정 결과 (detector.judge)
        items      꺼낸 엔트리 목록: name, state, status(complete/partial), payload
        text       본문 문단 목록 (section 번호 순)
        verified_text  그중 정상(complete) section 에서 나온 문단
        preview    미리보기 텍스트 (없으면 None)
        images     이미지 목록: name, status, kind, size
    """
    judged = judge(data)
    items = []
    for entry in judged["entries"]:
        if entry["state"] not in (NORMAL, PARTIAL):
            continue
        if entry["state"] == NORMAL and entry["crc_ok"] is not True:
            continue                         # 정상 판정인데 CRC 가 틀리면 믿지 않는다
        payload = payload_of(data, entry)
        if not payload and entry["original_size"]:
            continue
        items.append({"name": entry["name"], "state": entry["state"],
                      "status": "complete" if entry["state"] == NORMAL else "partial",
                      "payload": payload, "original_size": entry["original_size"]})

    sections = sorted((i for i in items if SECTION.match(i["name"])),
                      key=lambda i: int(SECTION.match(i["name"]).group(1)))
    text, verified = [], []
    for item in sections:
        paragraphs = section_text(item["payload"])
        text += paragraphs
        if item["status"] == "complete":
            verified += paragraphs

    preview = next((i for i in items if i["name"] == PREVIEW_TEXT and i["status"] == "complete"), None)
    images = [{"name": i["name"], "status": i["status"], "kind": image_kind(i["payload"]), "size": len(i["payload"])}
              for i in items if image_kind(i["payload"])]
    return {"judged": judged, "items": items, "text": text, "verified_text": verified,
            "preview": decode_preview(preview["payload"]) if preview else None, "images": images}


def safe_name(name):
    """엔트리 이름 → 저장용 파일 이름 (폴더 구분자와 윈도우에서 못 쓰는 글자 제거)."""
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name.replace("/", "__"))[:150]


def save(result, out_dir):
    out_dir.mkdir(parents=True, exist_ok=True)
    for item in result["items"]:
        suffix = "" if item["status"] == "complete" else ".partial"
        (out_dir / (safe_name(item["name"]) + suffix)).write_bytes(item["payload"])
    if result["text"]:
        (out_dir / "_text.txt").write_text("\n".join(result["text"]), encoding="utf-8")
    if result["preview"]:
        (out_dir / "_preview.txt").write_text(result["preview"], encoding="utf-8")


# ---------------------------------------------------------------- 출력
def print_one(path):
    result = extract(path.read_bytes())
    out_dir = ROOT / "results" / "recovered" / path.stem
    save(result, out_dir)
    print(f"{path.name}")
    for item in result["items"]:
        print(f"  [{item['status']:<8}] {len(item['payload']):>11,} / {item['original_size']:>11,} B  {item['name']}")
    chars = sum(len(p) for p in result["text"])
    verified = sum(len(p) for p in result["verified_text"])
    print(f"  본문: 문단 {len(result['text'])}개, {chars:,}자 (그중 정상 section 에서 {verified:,}자)")
    print(f"  미리보기 텍스트: {'있음 ' + format(len(result['preview']), ',') + '자' if result['preview'] else '없음'}")
    complete_images = sum(1 for i in result["images"] if i["status"] == "complete")
    print(f"  이미지: 온전한 것 {complete_images}개, 앞부분만 {len(result['images']) - complete_images}개")
    print(f"  → {out_dir}")


def print_all(folder):
    files = sorted(folder.glob("*.hwpx"))
    if not files:
        print(f"피해 문서가 없습니다: {folder}")
        return 1
    rows = []
    for path in files:
        result = extract(path.read_bytes())
        info = result["judged"]["footer"] or {}
        rows.append({
            "file": path.name, "family": info.get("family", ""), "interval": info.get("mode", ""),
            "complete": sum(1 for i in result["items"] if i["status"] == "complete"),
            "partial": sum(1 for i in result["items"] if i["status"] == "partial"),
            "text_chars": sum(len(p) for p in result["text"]),
            "verified_text_chars": sum(len(p) for p in result["verified_text"]),
            "preview_chars": len(result["preview"] or ""),
            "images_complete": sum(1 for i in result["images"] if i["status"] == "complete"),
            "images_partial": sum(1 for i in result["images"] if i["status"] == "partial"),
        })
    out_dir = ROOT / "results" / "recovery"
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / "extract_summary.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    print(f"피해 문서 {len(rows)}개 추출")
    for interval in sorted({r["interval"] for r in rows}, key=str):
        group = [r for r in rows if r["interval"] == interval]
        with_text = sum(1 for r in group if r["text_chars"])
        only_preview = sum(1 for r in group if not r["text_chars"] and r["preview_chars"])
        nothing = sum(1 for r in group if not r["text_chars"] and not r["preview_chars"])
        print(f"  {interval or '(감염 아님)'}: 문서 {len(group)}개 → 본문을 얻은 문서 {with_text}개, "
              f"미리보기 텍스트만 {only_preview}개, 글자를 못 얻은 문서 {nothing}개 / "
              f"이미지: 온전 {sum(r['images_complete'] for r in group)}개, 앞부분만 {sum(r['images_partial'] for r in group)}개")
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