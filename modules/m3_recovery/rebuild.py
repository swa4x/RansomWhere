"""
rebuild.py — 복구 결과로 HWPX 다시 묶기 (M3)

engine.recover 의 결과를 받아 새 HWPX 를 만든다. 이전 프로젝트의 rebuild_hwpx.py (White Phoenix 방식을
HWPX 에 옮긴 것)를 통합본으로 옮기고 단계를 나눴다. repair_xml 은 그 파일의 것을 그대로 가져왔다.

    Level 1  건진 본문으로 유효한 ZIP 과 필수 엔트리 구성, 복구되지 않은 지점 표시
    Level 2  CRC 로 확인된 이미지를 원래 이름 그대로 넣음 (본문의 참조가 그대로 이어짐)
    Level 3  살아 있는 section / header.xml / content.hpf 를 그대로 재사용 (문단 순서, 서식 유지)
    Level 4  없는 필수 구조만 틀(빈 HWPX)로 보완, 없는 서식 번호 참조를 고침, 목록(content.hpf)에 빠진 항목 추가

두 가지 방식
    strict    Complete(CRC 확인) 엔트리 + Partial 본문의 '완전히 닫힌 마지막 문단'까지. 미검증 조각은 넣지 않는다.
    extended  strict + 문서 끝 부록에 Resync 요소와 Fragment 조각을 등급 표시와 함께 싣는다.
    본문을 하나도 못 건졌고 미리보기 텍스트(CRC 확인)가 있으면 두 방식 모두 그것을 본문 자리에 싣는다.

원본 내용과 도구가 만든 것의 구분
    도구가 써 넣는 안내 문단은 모두 MARK("[복구 도구]") 로 시작한다. 보고서의 source 로도 구분한다.
        recovered  피해 문서에서 CRC 로 확인된 엔트리 그대로
        repaired   앞부분만 건진 XML 을 잘라 닫음 (뒤쪽은 없음)
        template   틀에서 가져옴 — 피해 문서의 내용이 아니다. 복구량에 세면 안 된다
        generated  도구가 새로 만든 구조 (목록 항목, 안내 문단, 부록)
한계: 결과가 한글(한컴오피스)에서 열리는지는 이 코드가 확인하지 못한다. ZIP·XML·내부 참조만 검사한다.
"""
import io
import re
import sys
import zipfile
from html import escape
from pathlib import Path
from xml.etree import ElementTree
from xml.parsers import expat

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "modules" / "m3_recovery"))
from engine import COMPLETE, PARTIAL, IMAGE_EXT, safe_name   # noqa: E402

MIMETYPE = b"application/hwp+zip"
MARK = "[복구 도구]"
SECTION = re.compile(r"^Contents/section(\d+)\.xml$")
XML_EXT = (".xml", ".hpf", ".rdf")
PARA_NS = b"http://www.hancom.co.kr/hwpml/2011/paragraph"
REF_KINDS = {"charPrIDRef": b"charPr", "paraPrIDRef": b"paraPr", "styleIDRef": b"style", "borderFillIDRef": b"borderFill"}
MEDIA = {".png": "image/png", ".jpg": "image/jpg", ".jpeg": "image/jpg", ".gif": "image/gif", ".bmp": "image/bmp",
         ".tif": "image/tif", ".tiff": "image/tif"}


def load_template(path):
    with zipfile.ZipFile(path, "r") as archive:
        return {info.filename: archive.read(info) for info in archive.infolist() if not info.is_dir()}


def repair_xml(payload):
    """앞부분만 남은 XML 을 루트 직속 요소(문단)가 완전히 닫힌 마지막 지점에서 잘라 닫는다. (고친 bytes|None, 남긴 수)"""
    try:
        payload.decode("utf-8")
    except UnicodeDecodeError as error:
        payload = payload[:error.start]
    state = {"depth": 0, "root": None, "cuts": []}

    def start(name, attrs):
        if state["depth"] == 0 and state["root"] is None:
            state["root"] = name
        state["depth"] += 1

    def end(name):
        state["depth"] -= 1
        if state["depth"] == 1:
            index = parser.CurrentByteIndex
            if payload[index:index + 2] != b"</" and payload[index - 1:index] == b">":
                state["cuts"].append(index)
            else:
                close = payload.find(b">", index)
                if close != -1:
                    state["cuts"].append(close + 1)

    parser = expat.ParserCreate()
    parser.StartElementHandler, parser.EndElementHandler = start, end
    try:
        for offset in range(0, len(payload), 65536):
            parser.Parse(payload[offset:offset + 65536], False)
        parser.Parse(b"", True)
    except expat.ExpatError:
        pass
    if state["root"] is None:
        return None, 0
    closing = b"</" + state["root"].encode("utf-8") + b">"
    cuts = state["cuts"]
    for kept in range(len(cuts), max(0, len(cuts) - 20), -1):
        candidate = payload[:cuts[kept - 1]] + closing
        try:
            ElementTree.fromstring(candidate)
            return candidate, kept
        except ElementTree.ParseError:
            continue
    return None, 0


def paragraph_prefix(section_xml):
    m = re.search(rb'xmlns:([A-Za-z0-9_]+)="' + re.escape(PARA_NS) + rb'"', section_xml[:4096])
    return m.group(1).decode() if m else "hp"


def make_paragraphs(texts, prefix):
    """글자열 목록 → 문단 XML (도구가 만든 구조). 서식은 문서의 0번 모양을 쓴다."""
    out = []
    for text in texts:
        clean = "".join(ch if ch >= " " or ch == "\t" else " " for ch in text)
        out.append(f'<{prefix}:p id="0" paraPrIDRef="0" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0">'
                   f'<{prefix}:run charPrIDRef="0"><{prefix}:t>{escape(clean, quote=False)}</{prefix}:t></{prefix}:run>'
                   f'</{prefix}:p>')
    return "".join(out).encode("utf-8")


def append_paragraphs(section_xml, paragraphs):
    """닫힌 section XML 의 루트 닫는 태그 앞에 문단을 넣는다."""
    at = section_xml.rstrip().rfind(b"</")
    return section_xml[:at] + paragraphs + section_xml[at:]


def defined_ids(header_xml):
    return {attr: {int(x) for x in re.findall(rb"<[A-Za-z0-9_]+:" + tag + rb'\s[^>]*?\bid="(\d+)"', header_xml)}
            for attr, tag in REF_KINDS.items()}


def fix_style_refs(section_xml, ids):
    """header.xml 에 없는 서식 번호를 가리키는 참조를 있는 번호로 바꾼다. 반환: (bytes, 바꾼 개수)"""
    changed = 0
    for attr, known in ids.items():
        if not known:
            continue
        fallback = str(min(known)).encode()

        def swap(m, known=known, fallback=fallback):
            nonlocal changed
            if int(m.group(2)) in known:
                return m.group(0)
            changed += 1
            return m.group(1) + fallback + b'"'
        section_xml = re.sub(rb"(\b" + attr.encode() + rb'=")(\d+)"', swap, section_xml)
    return section_xml, changed


def rebuild(result, template=None, mode="strict"):
    """engine.recover 결과 → (새 HWPX bytes, 보고서 dict).  mode: 'strict' 또는 'extended'"""
    template = template or {}
    chosen, source = {}, {}
    skipped = []
    for entry in result["entries"]:
        name = entry["name"]
        if name in chosen or not safe_name(name):
            continue
        if name.lower().endswith(XML_EXT) and (b"<!DOCTYPE" in entry["payload"] or b"<!ENTITY" in entry["payload"]):
            skipped.append({"name": name, "reason": "DOCTYPE/ENTITY 선언이 있는 XML 은 넣지 않음 (외부 엔티티·엔티티 폭탄 차단)"})
            continue
        if entry["grade"] == COMPLETE:
            chosen[name], source[name] = entry["payload"], "recovered"
        elif entry["grade"] == PARTIAL and name.lower().endswith(XML_EXT) and entry["method"] == 8:
            fixed, kept = repair_xml(entry["payload"])
            if fixed is None:
                skipped.append({"name": name, "reason": "앞부분만 남았고 닫을 수 있는 지점이 없음"})
            else:
                chosen[name], source[name] = fixed, "repaired"
        else:
            skipped.append({"name": name, "reason": f"{entry['grade']}: 확인되지 않은 바이트가 섞여 넣지 않음"})

    sections = sorted((n for n in chosen if SECTION.match(n)), key=lambda n: int(SECTION.match(n).group(1)))
    body_from_document = bool(sections)
    lost = [n for n, s in result["sections"].items() if s["grade"] != COMPLETE] or \
           ([] if body_from_document else ["Contents/section0.xml"])
    resync = [t for s in result["sections"].values() for t in s["resync_elements"]]
    fragments = [t for s in result["sections"].values() for t in s["resync_fragments"]]
    fragments += result["orphan"]["elements"] + result["orphan"]["fragments"]
    preview_used = False

    if not sections and "Contents/section0.xml" in template:      # 본문을 못 건짐: 틀의 빈 본문에 안내를 싣는다
        chosen["Contents/section0.xml"], source["Contents/section0.xml"] = template["Contents/section0.xml"], "template"
        sections = ["Contents/section0.xml"]
    generated_paragraphs = flow_paragraph_count = 0
    if sections:
        last = sections[-1]
        prefix = paragraph_prefix(chosen[last])
        notes = []
        if not body_from_document:
            notes.append(f"{MARK} 본문 엔트리를 복구하지 못했습니다.")
            if result["preview"] and result["preview"]["text"].strip():
                preview_used = True
                notes.append(f"{MARK} 아래는 문서에 함께 저장돼 있던 미리보기 텍스트입니다 (본문 앞부분의 사본, CRC 확인).")
                notes += [line for line in result["preview"]["text"].splitlines() if line.strip()]
        elif lost:
            notes.append(f"{MARK} 이 지점 이후의 본문 일부는 손상되어 복구되지 않았습니다. (손상된 본문: {', '.join(sorted(lost))})")
        flow = [(n, s["resync_flow"]) for n, s in result["sections"].items() if s.get("resync_flow")]
        if mode == "extended" and flow:
            # 손상 구간 뒤에서 읽힌 글자를 압축 스트림 순서대로 이어서 싣는다. 읽지 못한 자리는 □ 로 남긴다.
            notes.append(f"{MARK} 부록. 손상 구간 뒤에서 읽힌 글자를 읽힌 순서대로 이은 것입니다. "
                         f"□ 는 읽지 못한 자리이며 내용을 채워 넣지 않았습니다. 줄바꿈은 추정이고, "
                         f"문서 안의 원래 위치와 서식은 확인하지 못했습니다 (Resync·Fragment 등급, CRC 미확인).")
            for name, paragraphs in flow:
                notes.append(f"{MARK} {name}")
                notes += paragraphs
            flow_paragraph_count = sum(len(p) for _, p in flow)
            extra = result["orphan"]["elements"] + result["orphan"]["fragments"]
            if extra:
                notes.append(f"{MARK} 소속을 확인하지 못한 글자 조각 (Fragment 등급, 순서 보장 없음)")
                notes += extra
        elif mode == "extended" and (resync or fragments):
            if resync:
                notes.append(f"{MARK} 부록 1. 손상 구간 뒤에서 재동기화로 건진 문장 요소 (Resync 등급, CRC 미확인, 위치는 손상 지점 이후)")
                notes += resync
            if fragments:
                notes.append(f"{MARK} 부록 2. 위치와 문장 경계를 확인하지 못한 글자 조각 (Fragment 등급, 순서 보장 없음)")
                notes += fragments
        if notes:
            chosen[last] = append_paragraphs(chosen[last], make_paragraphs(notes, prefix))
            generated_paragraphs = len(notes)

    for name, payload in template.items():                         # Level 4: 없는 필수 구조만 틀로 보완
        if name in chosen or SECTION.match(name) or name.startswith(("Preview/", "BinData/")):
            continue
        chosen[name], source[name] = payload, "template"
    if "mimetype" not in chosen:
        chosen["mimetype"], source["mimetype"] = MIMETYPE, "generated"

    # 구역 수와 구역 목록을 실제 section 에 맞춘다 (틀은 구역이 1개라, 그대로 두면 한글이 첫 구역만 보여 준다)
    section_names = sorted(n for n in chosen if SECTION.match(n))
    if "Contents/header.xml" in chosen:
        chosen["Contents/header.xml"] = re.sub(rb'secCnt="\d+"', b'secCnt="%d"' % len(section_names),
                                               chosen["Contents/header.xml"], count=1)
    rdf_name = "META-INF/container.rdf"
    if rdf_name in chosen:
        rdf, pkg = chosen[rdf_name], b"http://www.hancom.co.kr/hwpml/2016/meta/pkg#"
        document_mark = b'<rdf:Description rdf:about=""><rdf:type '
        for name in section_names:
            if b'rdf:about="' + name.encode() + b'"' in rdf:
                continue
            block = (b'<rdf:Description rdf:about=""><ns0:hasPart xmlns:ns0="' + pkg + b'" rdf:resource="'
                     + name.encode() + b'"/></rdf:Description><rdf:Description rdf:about="' + name.encode()
                     + b'"><rdf:type rdf:resource="' + pkg + b'SectionFile"/></rdf:Description>')
            mark = document_mark if document_mark in rdf else b"</rdf:RDF>"
            rdf = rdf.replace(mark, block + mark, 1)
        chosen[rdf_name] = rdf

    # 내부 참조 정리와 검사
    refs_fixed = 0
    header = chosen.get("Contents/header.xml")
    if header:
        ids = defined_ids(header)
        for name in sections:
            chosen[name], count = fix_style_refs(chosen[name], ids)
            refs_fixed += count
    hpf_name, added_items = "Contents/content.hpf", 0
    if hpf_name in chosen:
        hpf = chosen[hpf_name]
        listed = set(re.findall(rb'href="([^"]+)"', hpf))
        items, spine = b"", b""
        for name in sorted(chosen):
            if name.encode() in listed:
                continue
            if SECTION.match(name):
                key = Path(name).stem.encode()
                items += b'<opf:item id="' + key + b'" href="' + name.encode() + b'" media-type="application/xml"/>'
                spine += b'<opf:itemref idref="' + key + b'" linear="yes"/>'
            elif name.startswith("BinData/") and name.lower().endswith(IMAGE_EXT):
                key, ext = Path(name).stem.encode(), Path(name).suffix.lower()
                items += (b'<opf:item id="' + key + b'" href="' + name.encode() + b'" media-type="'
                          + MEDIA[ext].encode() + b'" isEmbeded="1"/>')
        if items and b"</opf:manifest>" in hpf:
            hpf = hpf.replace(b"</opf:manifest>", items + b"</opf:manifest>", 1)
            if spine and b"</opf:spine>" in hpf:
                hpf = hpf.replace(b"</opf:spine>", spine + b"</opf:spine>", 1)
            chosen[hpf_name] = hpf
            added_items = items.count(b"<opf:item ")
            if source[hpf_name] == "recovered":
                source[hpf_name] = "recovered+generated"
    image_ids = {Path(n).stem for n in chosen if n.startswith("BinData/")}
    wanted = {m.decode() for name in sections for m in re.findall(rb'binaryItemIDRef="([^"]+)"', chosen[name])}
    dangling_images = sorted(wanted - image_ids)
    dangling_styles = 0
    if header:
        ids = defined_ids(header)
        for name in sections:
            for attr, known in ids.items():
                dangling_styles += sum(1 for v in re.findall(rb"\b" + attr.encode() + rb'="(\d+)"', chosen[name])
                                       if known and int(v) not in known)

    original_method = {e["name"]: e.get("method") for e in result["entries"]}
    order = ["mimetype", "version.xml", "Contents/header.xml"]
    names = [n for n in order if n in chosen] + sorted(n for n in chosen if n not in order)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in names:
            # 피해 문서에서 온 엔트리는 원래의 저장 방식(무압축 / DEFLATE)을 따른다. 전에는 이미지를 모두 무압축으로
            # 넣어, 압축돼 있던 BMP 가 많은 문서는 재조립본이 원본의 몇 배로 커졌다.
            stored = name == "mimetype" or original_method.get(name) == 0
            archive.writestr(zipfile.ZipInfo(name), chosen[name],
                             compress_type=zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED)
    xml_errors = []
    for name in names:
        if name.lower().endswith(XML_EXT):
            try:
                ElementTree.fromstring(chosen[name])
            except ElementTree.ParseError as error:
                xml_errors.append(f"{name}: {error}")
    count = lambda kind: sum(1 for s in source.values() if s.startswith(kind))   # noqa: E731
    report = {
        "mode": mode,
        "notice": "한글에서 열리는지는 확인하지 않음. source 가 template / generated 인 것은 피해 문서의 내용이 아님.",
        "entries": [{"name": n, "size": len(chosen[n]), "source": source[n]} for n in names],
        "skipped": skipped,
        "counts": {k: count(k) for k in ("recovered", "repaired", "template", "generated")},
        "body_from_document": body_from_document, "preview_used": preview_used,
        "header_from_document": source.get("Contents/header.xml", "").startswith(("recovered", "repaired")),
        "content_hpf_from_document": source.get(hpf_name, "").startswith(("recovered", "repaired")),
        "images_included": sum(1 for n in names if n.startswith("BinData/") and n.lower().endswith(IMAGE_EXT)),
        "generated_paragraphs": generated_paragraphs,
        "appendix_resync_elements": len(resync) if mode == "extended" else 0,
        "appendix_fragments": len(fragments) if mode == "extended" else 0,
        "appendix_flow_paragraphs": flow_paragraph_count,
        "manifest_items_added": added_items, "style_refs_fixed": refs_fixed,
        "dangling_style_refs": dangling_styles, "dangling_image_refs": dangling_images,
        "xml_errors": xml_errors, "lost_sections": sorted(lost),
        "hancom_open_checked": False,
    }
    return buffer.getvalue(), report


def document_text(hwpx_bytes):
    """재조립본의 본문에서 (원본에서 온 hp:t 글자열, 도구가 넣은 안내·부록 글자열) 을 나눠 돌려준다 (평가용)."""
    original, generated = [], []
    with zipfile.ZipFile(io.BytesIO(hwpx_bytes)) as archive:
        for name in sorted((n for n in archive.namelist() if SECTION.match(n)),
                           key=lambda n: int(SECTION.match(n).group(1))):
            root = ElementTree.fromstring(archive.read(name))
            texts = [t for t in ("".join(el.itertext()) for el in root.iter() if el.tag.endswith("}t")) if t]
            cut = next((i for i, t in enumerate(texts) if t.startswith(MARK)), len(texts))
            original += texts[:cut]
            generated += texts[cut:]
    return original, generated
