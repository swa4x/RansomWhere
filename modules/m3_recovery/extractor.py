"""
extractor.py — 텍스트·이미지 추출 (M3)

판정 모듈(M2)의 결과를 받아 엔트리 내용을 꺼낸다. 원본·라벨·키는 보지 않는다.

    정상       전체를 꺼낸다 (CRC-32 로 확인된 것)                → complete
    부분손상   안전 길이까지만 꺼낸다. 암호문은 건드리지 않는다    → partial
    암호화     꺼낼 것이 없다

본문 텍스트는 Contents/section*.xml 의 <hp:t> 에서 뽑는다. 앞부분만 남은 XML 은
끊기는 곳까지 읽는다.

    닫힌 조각     </hp:t> 까지 다 있는 글자. 항상 쓴다.
    잘린 끝 조각  <hp:t> 가 열린 채로 XML 이 끝났을 때 그 안에 모인 글자.
                  KEEP_TAIL 이 True 면 쓴다 (기본). 아래 조건을 모두 만족할 때만:
                    - XML 이 '끝에서 잘린' 것이어야 한다 (중간이 깨진 것이면 쓰지 않는다)
                    - 반쯤 잘린 글자(UTF-8 한 글자의 일부), 반쯤 잘린 태그, 반쯤 잘린 &amp; 같은 표기는 버린다
                  그래서 잘린 끝 조각도 원본 글자의 앞부분이다. 다만 문장이 중간에서 끊겨 있다.

실행:
    python modules/m3_recovery/extractor.py <피해 문서>    한 파일 추출 → results/recovered/<이름>/
    python modules/m3_recovery/extractor.py                dataset/sim_medusa_v4 전체 요약
    python modules/m3_recovery/extractor.py --dir <폴더>    다른 폴더 전체 요약 (예: dataset/sim_royal)
    (어느 것이든 --no-tail 을 붙이면 잘린 끝 조각을 쓰지 않는다 = 이전 동작)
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
KEEP_TAIL = True         # 잘린 끝 조각(닫히지 않은 마지막 <hp:t>)도 쓸지. False 면 이전 동작


# ---------------------------------------------------------------- 1. 엔트리 내용 꺼내기
def payload_of(data, entry):
    """엔트리의 내용. 부분손상이면 안전 길이까지만."""
    start = entry["data_offset"]
    body = data[start:start + entry["safe_length"]]
    if entry["method"] == 8:
        body, _, _ = inflate_prefix(body)
    return body


# ---------------------------------------------------------------- 2. 본문 텍스트
def cut_at_end(rest):
    """파서가 멈춘 곳부터 끝까지 남은 바이트(rest)가 '끝에서 잘린 것'으로 설명되는가.

    설명되는 경우: 남은 것이 없음 / 닫히지 않은 태그 하나 / 끝나지 않은 &...; 표기 / UTF-8 한 글자의 일부.
    그 밖에는 XML 중간이 깨진 것으로 본다.
    """
    if not rest:
        return True
    if rest[:1] == b"<":
        return b">" not in rest
    if rest[:1] == b"&":
        return b";" not in rest and len(rest) <= 12
    return len(rest) <= 3 and rest[0] >= 0xC0 and all(0x80 <= b < 0xC0 for b in rest[1:])


def read_section(xml_bytes, keep_tail=None):
    """section XML → (문단 목록, 잘린 끝 조각의 글자 수).

    XML 이 중간에 끊겨 있어도 읽을 수 있는 데까지 읽는다.
    keep_tail 이 None 이면 KEEP_TAIL 을 따른다.
    """
    if keep_tail is None:
        keep_tail = KEEP_TAIL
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
            if depth_in_t[0] == 0:           # <hp:t> 가 닫힘
                line.append("".join(piece))
                piece.clear()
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
    stopped_at = None
    try:
        parser.Parse(xml_bytes, True)
    except expat.ExpatError:
        stopped_at = parser.ErrorByteIndex   # 끊긴 지점. 여기까지 모은 것만 쓴다

    tail = ""
    if keep_tail and depth_in_t[0] and stopped_at is not None and cut_at_end(xml_bytes[stopped_at:]):
        tail = "".join(piece)                # 열린 <hp:t> 안에 모인 글자 (잘린 끝 조각)
        if tail.strip():
            line.append(tail)
        else:
            tail = ""
    if line:
        paragraphs.append("".join(line))     # 끊긴 문단에서 얻은 조각
    return [p for p in paragraphs if p.strip()], len(tail)


def section_text(xml_bytes, keep_tail=None):
    """section XML → 문단 목록"""
    return read_section(xml_bytes, keep_tail)[0]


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
def extract(data, keep_tail=None):
    """피해 문서 바이트 → 추출 결과 dict. keep_tail: 잘린 끝 조각을 쓸지 (None 이면 KEEP_TAIL)

        judged     판정 결과 (detector.judge)
        items      꺼낸 엔트리 목록: name, state, status(complete/partial), payload
        text       본문 문단 목록 (section 번호 순)
        verified_text  그중 정상(complete) section 에서 나온 문단
        preview    미리보기 텍스트 (없으면 None)
        images     이미지 목록: name, status, kind, size
        tails      잘린 끝 조각 목록: name(section 이름), chars(글자 수)
    """
    judged = judge(data)
    items = []
    for entry in judged["entries"] + judged["headerless"]:   # headerless: 목차로만 찾은 엔트리 (헤더가 암호화됨)
        if entry["state"] not in (NORMAL, PARTIAL):
            continue
        if entry["state"] == NORMAL and entry["crc_ok"] is not True:
            continue                         # 정상 판정인데 CRC 가 틀리면 믿지 않는다
        payload = payload_of(data, entry)
        if not payload and entry["original_size"]:
            continue
        items.append({"name": entry["name"], "state": entry["state"],
                      "status": "complete" if entry["state"] == NORMAL else "partial",
                      "payload": payload, "original_size": entry["original_size"],
                      "from_directory": entry.get("from_directory", False)})

    sections = sorted((i for i in items if SECTION.match(i["name"])),
                      key=lambda i: int(SECTION.match(i["name"]).group(1)))
    text, verified, tails = [], [], []
    for item in sections:
        paragraphs, tail_chars = read_section(item["payload"], keep_tail)
        text += paragraphs
        if tail_chars:
            tails.append({"name": item["name"], "chars": tail_chars})
        if item["status"] == "complete":
            verified += paragraphs

    preview = next((i for i in items if i["name"] == PREVIEW_TEXT and i["status"] == "complete"), None)
    images = [{"name": i["name"], "status": i["status"], "kind": image_kind(i["payload"]), "size": len(i["payload"])}
              for i in items if image_kind(i["payload"])]
    return {"judged": judged, "items": items, "text": text, "verified_text": verified,
            "preview": decode_preview(preview["payload"]) if preview else None, "images": images, "tails": tails}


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
    for tail in result["tails"]:
        print(f"  잘린 끝 조각: {tail['name']} 의 마지막 {tail['chars']:,}자 (문장이 중간에서 끊겨 있음)")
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
            "tail_chars": sum(t["chars"] for t in result["tails"]),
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
    global KEEP_TAIL
    argv = [a for a in sys.argv[1:] if a != "--no-tail"]
    if "--no-tail" in sys.argv[1:]:
        KEEP_TAIL = False
    if len(argv) > 1 and argv[0] == "--dir":
        return print_all(Path(argv[1]))
    if argv:
        print_one(Path(argv[0]))
        return 0
    return print_all(ROOT / "dataset" / "sim_medusa_v4")


if __name__ == "__main__":
    sys.exit(main())