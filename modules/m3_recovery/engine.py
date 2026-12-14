"""
engine.py — 복합 복구 엔진 (M3)

피해 문서에 남은 구조 정보를 여러 경로로 찾아 한 결과로 모은다. 기존 모듈은 수정하지 않고 불러 쓴다.

    1. 로컬 헤더 기반 추출        m3_recovery/extractor.extract            (팀 기존 방식 그대로)
    2. 목차(Central Directory) 보조 탐색   이 파일의 scan_central_directory     (새로 추가)
       - 로컬 헤더(이름표)를 잃은 엔트리를 목차 레코드로 찾는다. 목차 끝 표시(EOCD)는 필요 없다.
       - 위치는 '인접 엔트리 계산'이나 CRC-32 로 확인된 것만 확정으로 보고, 아니면 후보로 표시한다.
       - 데이터가 온전하면 풀어서 크기 + CRC-32 를 목차 값과 대조한다 (손상 구간을 몰라도 가능).
    3. DEFLATE 재동기화           m3_recovery/deflate_resync                (기존 공통 모듈)
       - 로컬 헤더로 찾은 엔트리와 목차로 찾은 엔트리에 같은 함수를 쓴다.
    4. 떠돌이 블록 탐색 (orphan)  어느 엔트리인지 모르는 평문 구간에서 DEFLATE 블록 머리를 찾아 푼다.
       - 위치와 소속을 모르므로 결과는 전부 Fragment 등급이다.

패밀리별 분기는 없다. 패밀리마다 다른 것은 손상 구간 목록뿐이고 그것은 identify / patterns 가 정한다.

신뢰 등급 (grade)
    Complete  크기 + CRC-32 가 헤더(또는 목차) 값과 일치                         crc_verified = True
    Partial   손상 구간 앞의 정상 부분 (압축 해제는 됐지만 CRC 로는 확인 못 함)
    Resync    손상 구간 뒤에서 재동기화로 얻은, 모든 바이트가 확정된 hp:t 요소
    Fragment  확정 글자지만 요소 경계나 위치를 확인하지 못한 조각
    Unknown   내용을 확인할 수 없음 (결과에 넣지 않고 사유만 기록)
원본과 대조했는지는 이 모듈이 알 수 없다. 평가 스크립트가 따로 기록한다 (truth_checked).

안전장치: 엔트리 1개 해제 상한 256 MB, 문서 합계 상한 1 GB, 엔트리 이름의 경로 이탈 차단,
          XML 은 텍스트 추출에만 쓰고 외부 엔티티를 읽지 않는 파서(expat 기본, 정규식)를 쓴다.

실행:  python3 modules/m3_recovery/engine.py <피해 문서>
"""
import struct
import sys
import time
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _folder in ("common", "m2_detector", "m3_recovery"):
    _path = str(ROOT / "modules" / _folder)
    if _path not in sys.path:
        sys.path.insert(0, _path)
from hwpx_core import find_entries, inflate_prefix, overlaps, read_local_header   # noqa: E402  팀 공통
from extractor import extract, PREVIEW_TEXT, decode_preview       # noqa: E402  팀 추출
import damage_probe as P  # noqa: E402
import deflate_resync as D                                        # noqa: E402  공통 재동기화

CD_SIG, EOCD_SIG = b"PK\x01\x02", b"PK\x05\x06"
CD_HEADER = struct.Struct("<4sHHHHHHIIIHHHHHII")                  # 46 B
MAX_ENTRY = 256 * 1024 * 1024
MAX_TOTAL = 1024 * 1024 * 1024
ORPHAN_GAP_LIMIT = 600 * 1024        # 이보다 큰 미확인 구간은 이미지로 보고 건너뛴다 (본문 최대 456 KB 실측 기준)
ORPHAN_BUDGET = 2 * 1024 * 1024      # 문서 1개에서 블록 머리를 찾아볼 총 바이트 상한
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff")
COMPLETE, PARTIAL, RESYNC, FRAGMENT, UNKNOWN = "Complete", "Partial", "Resync", "Fragment", "Unknown"


def safe_name(name):
    """ZIP 안 경로로 쓸 수 있는 이름인가 (경로 이탈, 절대 경로, 제어 문자 차단)."""
    if not name or name.startswith(("/", "\\")) or "\\" in name or ":" in name or name.endswith("/"):
        return False
    return ".." not in name.split("/") and not any(ord(ch) < 0x20 for ch in name)


# ---------------------------------------------------------------- 목차(Central Directory)
def read_cd_record(data, pos, ranges):
    if pos + CD_HEADER.size > len(data):
        return None
    (_, _made, _need, flags, method, _t, _d, crc, csize, usize, name_len, extra_len, comment_len,
     _disk, _ia, _ea, local_offset) = CD_HEADER.unpack_from(data, pos)
    end = pos + CD_HEADER.size + name_len + extra_len + comment_len
    if method not in (0, 8) or flags & 0x0001 or not 0 < name_len <= 512 or end > len(data):
        return None
    if csize > MAX_ENTRY or usize > MAX_ENTRY or local_offset + 30 + name_len + csize > pos:
        return None                                   # 엔트리는 목차보다 앞에 있어야 한다
    if ranges and overlaps(pos, end, ranges):
        return None                                   # 손상 구간에 걸린 레코드는 믿지 않는다
    try:
        name = data[pos + 46:pos + 46 + name_len].decode("utf-8")
    except UnicodeDecodeError:
        return None
    if not safe_name(name):
        return None
    return {"name": name, "cd_offset": pos, "cd_end": end, "method": method, "crc32": crc,
            "compressed_size": csize, "original_size": usize, "header_offset": local_offset,
            "name_len": name_len, "cd_extra_len": extra_len, "has_descriptor": bool(flags & 0x0008)}


def scan_central_directory(data, ranges=None):
    """파일 전체에서 목차 레코드를 서명으로 찾는다. 목차 끝 표시(EOCD)가 없어도 된다.

    반환: {"records": [...], "eocd": 목차 끝 표시가 온전한가, "declared": EOCD 가 적은 엔트리 수 또는 None}
    """
    records, seen = [], set()
    pos = data.find(CD_SIG)
    while pos != -1:
        record = read_cd_record(data, pos, ranges)
        if record is not None and record["name"] not in seen:
            seen.add(record["name"])
            records.append(record)
        pos = data.find(CD_SIG, pos + 4)
    declared, eocd_ok = None, False
    at = data.rfind(EOCD_SIG)
    if at != -1 and at + 22 <= len(data) and not (ranges and overlaps(at, at + 22, ranges)):
        total, cd_size, cd_start = struct.unpack_from("<HII", data, at + 10)
        if cd_start + cd_size <= at and total < 65535:
            declared, eocd_ok = total, True
    return {"records": records, "eocd": eocd_ok, "declared": declared}


def locate_cd_entries(data, directory, known_names, ranges):
    """목차 레코드 중 로컬 헤더를 잃은 엔트리의 데이터 위치를 정한다.

    확정 방법
        lfh       로컬 헤더가 실제로 읽힘 (잃지 않음. 기존 방식이 이미 처리하므로 여기서는 건너뜀)
        adjacent  (다음 엔트리의 헤더 위치 - 압축 크기) 가 (헤더 위치 + 30 + 이름 길이 [+ extra]) 와 일치
        (CRC 로 확정되는 경우는 recover_cd_entry 가 location 을 'crc' 로 올린다)
    둘 다 아니면 location = 'candidate' (후보). 후보는 결과를 낮은 등급으로만 쓴다.
    """
    records = sorted(directory["records"], key=lambda r: r["header_offset"])
    cd_start = min((r["cd_offset"] for r in records), default=len(data))
    located = []
    for index, record in enumerate(records):
        if record["name"] in known_names or record["has_descriptor"]:
            continue
        header = read_local_header(data, record["header_offset"])
        if header is not None and header["name"] == record["name"] \
                and not (ranges and overlaps(record["header_offset"], header["data_offset"], ranges)):
            continue                                  # 로컬 헤더가 살아 있음
        guesses = {record["header_offset"] + 30 + record["name_len"],
                   record["header_offset"] + 30 + record["name_len"] + record["cd_extra_len"]}
        next_offset = records[index + 1]["header_offset"] if index + 1 < len(records) else cd_start
        by_next = next_offset - record["compressed_size"]
        entry = dict(record)
        if by_next in guesses:
            entry.update(data_offset=by_next, location="adjacent")
        else:
            entry.update(data_offset=min(guesses), location="candidate")
        located.append(entry)
    return located


def recover_cd_entry(data, entry, ranges):
    """목차로 찾은 엔트리 1개를 복구한다. 반환 dict: grade, payload, crc_verified, location, reason, segments"""
    start, size = entry["data_offset"], entry["compressed_size"]
    end = start + size
    out = {"name": entry["name"], "origin": "cd", "method": entry["method"], "location": entry["location"],
           "grade": UNKNOWN, "crc_verified": False, "payload": b"", "original_size": entry["original_size"],
           "reason": "", "segments": None, "intact_ranges": None, "header": entry}
    if end > len(data):
        out["reason"] = "데이터 범위가 파일 밖"
        return out
    damaged = bool(ranges) and overlaps(start, end, ranges)
    if not damaged:
        body = data[start:end]
        try:
            if entry["method"] == 8:
                engine = zlib.decompressobj(-15)
                body = engine.decompress(body, min(entry["original_size"], MAX_ENTRY) + 1)
        except zlib.error:
            body = None
        if body is not None and len(body) == entry["original_size"] \
                and (zlib.crc32(body) & 0xFFFFFFFF) == entry["crc32"]:
            out.update(grade=COMPLETE, crc_verified=True, payload=body, location="crc")
            return out
        out["reason"] = "CRC-32 불일치" + ("" if ranges else " (손상 구간을 몰라 부분 복구를 시도하지 않음)")
        if not ranges:
            return out
    if not ranges:
        return out
    if entry["method"] == 0:
        spans = D.stored_intact_ranges(entry, ranges)
        if spans:
            out.update(grade=PARTIAL, payload=data[start:end], intact_ranges=spans,
                       reason="무압축 엔트리: 손상 구간 밖 바이트만 원본과 같음")
        else:
            out["reason"] = "엔트리 전체가 손상 구간"
        return out
    if not D.SECTION_RE.match(entry["name"]):
        # 본문이 아닌 압축 엔트리(BMP 이미지, header.xml 등)는 앞부분만 본다. 뒤쪽 재동기화는 글자 조각을 얻기 위한
        # 것이라 본문에만 쓸모가 있고, 수 MB 이미지에 돌리면 시간만 든다.
        first = min((max(s, start) for s, e in ranges if s < end and e > start), default=end)
        if first > start:
            body, _finished, _used = inflate_prefix(data[start:first])
            if body:
                out.update(grade=PARTIAL, payload=body, reason="앞부분만 정상 (본문이 아니라 재동기화하지 않음)")
                return out
        out["reason"] = "데이터 시작부가 손상 구간 (본문이 아니라 재동기화하지 않음)"
        return out
    info = D.resync_entry(data, entry, ranges)
    out["segments"] = info["segments"]
    prefix = next((s for s in info["segments"] if s["kind"] == "prefix"), None)
    if prefix is not None and prefix["out"]:
        out.update(grade=PARTIAL, payload=prefix["out"], reason="앞부분만 정상")
    elif any(s["kind"] != "prefix" for s in info["segments"]):
        out.update(grade=RESYNC, reason="앞부분(허프만 표 포함) 손상, 뒤쪽 블록에서 재동기화")
    else:
        out["reason"] = "허프만 표 손상, 뒤쪽에 쓸 수 있는 블록 머리 없음" if info["holes"] else "손상 구간과 겹치지 않는데 CRC 불일치"
    return out


HOLE = "□"                 # 읽지 못한 자리 표시
FLOW_PARAGRAPH_GAP = 120   # 조각 사이가 이만큼(바이트) 이상 벌어지면 다른 문단으로 본다 (표시용 추정)
FLOW_INWORD_GAP = 16       # 이보다 짧고 태그 흔적이 없으면 글자 몇 개가 빠진 자리로 본다


def _inside_text_element(out, at):
    """at 바로 앞의 태그가 글자 요소를 여는 태그(<hp:t>, <hp:t ...>)인가."""
    lt = out.rfind(b"<", max(0, at - 256), at)
    return lt >= 0 and D.T_OPEN.fullmatch(bytes(out[lt:at])) is not None


def flow_structure(out, known):
    """재동기화로 풀린 한 구간 → [[(이음표, 조각 글), ...], ...]  (문단마다 조각 목록)

    조각들은 압축 스트림 안에서 순서와 간격이 확정돼 있다. 그 순서대로 잇고, 읽지 못한 자리에는 HOLE(□) 을 둔다.
    내용을 채워 넣거나 추정하지 않는다. 줄바꿈만 추정이다: 조각 사이가 FLOW_PARAGRAPH_GAP 이상이거나
    문단 태그 흔적이 보이면 문단을 나눈다.
    이음표: ""(사이가 전부 확정된 태그) / HOLE(글자 몇 개가 빠짐) / " □ "(태그가 섞였을 수 있는 빈자리)
    이은 글에는 짧은 토막(숫자 "10", 기호 "(%)" 등)도 싣는다. 빼면 "전년보다" + "감소" 처럼 사이 글자가
    표시 없이 사라진 문장이 된다. 공백뿐인 토막은 글자 요소(<hp:t>) 바로 안에 있는 것만 싣는다.
    """
    pieces = [(at, body) for at, body in D.known_text_fragments(out, known, (), min_chars=0)
              if body.strip() or _inside_text_element(out, at)]
    paragraphs, current, previous_end = [], [], None
    for at, body in pieces:
        joiner = ""
        if previous_end is None:
            if at > 0 and known.find(b"\x00", max(0, at - 8), at) != -1:
                joiner = HOLE
        else:
            gap_known = bytes(known[previous_end:at])
            gap_bytes = bytes(b for b, k in zip(out[previous_end:at], gap_known) if k)
            gap, unknown = at - previous_end, gap_known.count(0)
            if gap >= FLOW_PARAGRAPH_GAP or b"hp:p" in gap_bytes or b"lineseg" in gap_bytes:
                if current:
                    paragraphs.append(current)
                current, joiner = [], (HOLE if unknown else "")
            elif unknown == 0:
                joiner = ""
            elif gap <= FLOW_INWORD_GAP and b"<" not in gap_bytes and b">" not in gap_bytes:
                joiner = HOLE
            else:
                joiner = f" {HOLE} "
        current.append((joiner, body))
        previous_end = at + len(body.encode("utf-8"))
    if current:
        paragraphs.append(current)
    return paragraphs


def flow_paragraphs(out, known):
    """flow_structure 를 화면에 실을 문단 문자열로 만든다. 반환: [문단 문자열]"""
    return ["".join(joiner + body for joiner, body in paragraph) for paragraph in flow_structure(out, known)]


def section_paragraphs(payload):
    """본문 XML(앞부분만 남은 것 포함)에서 완성된 글자 요소를 순서대로 꺼낸다."""
    return [text for _, text in D.known_text_elements(payload, b"\x01" * len(payload))]


# ---------------------------------------------------------------- 떠돌이 블록 탐색
def orphan_scan(data, claimed, ranges, content_end):
    """어느 엔트리에도 속하지 않은 평문 구간에서 DEFLATE dynamic 블록 머리를 찾아 푼다 (소속·위치 미상)."""
    busy = sorted(list(claimed) + [tuple(r) for r in ranges])
    gaps, cursor = [], 0
    for s, e in busy:
        if s > cursor:
            gaps.append((cursor, min(s, content_end)))
        cursor = max(cursor, e)
    if cursor < content_end:
        gaps.append((cursor, content_end))
    found = {"elements": [], "fragments": [], "segments": 0, "scanned_bytes": 0, "skipped_large_gaps": 0}
    budget = ORPHAN_BUDGET
    for start, end in gaps:
        length = end - start
        if length < 64:
            continue
        if length > ORPHAN_GAP_LIMIT or length > budget:
            found["skipped_large_gaps"] += 1
            continue
        budget -= length
        found["scanned_bytes"] += length
        buf = data[start:end] + bytes(16)
        end_bit, resume = length * 8, 0
        for pos, _block in D.find_dynamic_headers(buf, 0, end_bit):
            if pos < resume:
                continue
            status, stop, _carry, _passed, out, known = D._run(buf, pos, end_bit, None, MAX_ENTRY)
            good = status == "final" or (status == "truncated" and len(out) >= D.MIN_HEADER_SEGMENT)
            if not good or not D.utf8_consistent(out, known):
                continue
            resume = stop
            if b"<hh:" in out or b"</hh:" in out or b"<opf:" in out:
                continue                              # header.xml / content.hpf 로 보이면 본문이 아니므로 버린다
            found["segments"] += 1
            elements = D.known_text_elements(out, known)
            covered = []
            for m in D.T_OPEN.finditer(out):
                close = out.find(b"</" + m.group(1) + b"t>", m.end())
                if close >= 0 and known.find(b"\x00", m.start(), close) == -1:
                    covered.append((m.start(), close))
            # 소속 section 과 위치를 모르므로 요소도 Fragment 등급으로만 낸다
            found["elements"].extend(t for _, t in elements)
            found["fragments"].extend(t for _, t in D.known_text_fragments(out, known, covered))
    return found


# ---------------------------------------------------------------- 문서 1개
def recover(data, damage_ranges=None, use_cd=True, use_resync=True, use_orphan=False, keep_bytes=False,
            use_probe=True):
    """피해 문서 → 복합 복구 결과.

    damage_ranges  None 이면 팀 판정 모듈(identify)이 정한 구간을 쓴다. 모르면 CRC 로 확인되는 것만 건진다.
    반환 dict
        base        extractor.extract 결과 그대로 (기존 방식)
        entries     [{name, origin(lfh|cd), grade, crc_verified, location, payload, reason ...}]
        sections    {이름: {origin, grade, crc_verified, payload, resync_elements, resync_fragments, report}}
        orphan      떠돌이 블록 탐색 결과 (전부 Fragment 등급)
        preview     {text, origin} 또는 None  (Complete 등급인 Preview/PrvText.txt 만)
        cd          {records, eocd, declared, located, complete, candidates}
        failures    [{name, reason}]  복구하지 못한 엔트리와 사유
    """
    base = extract(data)
    info = base["judged"]["footer"]
    ranges = damage_ranges if damage_ranges is not None else (info or {}).get("ranges")
    ranges = [tuple(r) for r in ranges] if ranges else []
    content_end = (info or {}).get("content_end") or len(data)
    source = "given" if damage_ranges is not None and ranges else ("identify" if ranges else "none")
    probe_report = None
    if not ranges and use_probe:
        # 구간을 모르는 문서: 로컬 헤더 + 목차로 엔트리를 모두 찾고, 엔트리 안을 탐색해 손상 구간을 계산한다.
        body = data[:content_end] if content_end < len(data) else data
        directory = scan_central_directory(body) if use_cd else {"records": [], "eocd": False, "declared": None}
        by_cd = {r["name"]: r for r in directory["records"]}
        alive = [h for h in D.all_local_headers(data, content_end) if safe_name(h["name"])
                 and (h["name"] not in by_cd or by_cd[h["name"]]["header_offset"] == h["header_offset"])]
        lost = locate_cd_entries(data, directory, {h["name"] for h in alive}, [])
        probe_report = P.probe(data, alive + lost, [(e["header_offset"], e["data_offset"]) for e in lost])
        ranges = probe_report["ranges"]
        source = "probe" if ranges else "none"
    result = {"base": base, "ranges_known": bool(ranges), "ranges_source": source, "ranges": list(ranges),
              "probe": probe_report, "entries": [], "sections": {}, "failures": [],
              "orphan": {"elements": [], "fragments": [], "segments": 0, "scanned_bytes": 0, "skipped_large_gaps": 0},
              "preview": None, "cd": {"records": 0, "eocd": False, "declared": None, "located": 0, "complete": 0,
                                      "candidates": 0}}
    total = 0
    # 팀 판정 모듈은 로컬 헤더로 찾은 엔트리(entries)와, 온전한 목차로만 찾은 엔트리(headerless)를 함께 준다.
    judged = {e["name"]: e for e in base["judged"].get("headerless", [])}
    judged.update({e["name"]: e for e in base["judged"]["entries"]})
    for item in base["items"]:
        complete = item["status"] == "complete"
        via_cd = bool(item.get("from_directory"))
        result["entries"].append({"name": item["name"], "origin": "cd" if via_cd else "lfh",
                                  "method": judged[item["name"]]["method"],
                                  "grade": COMPLETE if complete else PARTIAL, "crc_verified": complete,
                                  "location": ("crc" if complete else "adjacent") if via_cd else "lfh",
                                  "payload": item["payload"], "reason": "",
                                  "original_size": item["original_size"]})
        total += len(item["payload"])

    headers = D.all_local_headers(data, content_end)
    known = {h["name"] for h in headers if not (ranges and overlaps(h["header_offset"], h["data_offset"], ranges))}
    claimed = [(h["header_offset"], h["data_offset"] + h["compressed_size"]) for h in headers if h["name"] in known]

    # 로컬 헤더는 살아 있는데 기존 방식이 내놓지 않은 엔트리(구간을 스스로 계산한 문서의 손상 엔트리)
    resynced_here = set()
    if ranges:
        have = {e["name"] for e in result["entries"]}
        for header in headers:
            if header["name"] not in known or header["name"] in have or not safe_name(header["name"]):
                continue
            if not overlaps(header["data_offset"], header["data_offset"] + header["compressed_size"], ranges):
                continue
            got = recover_cd_entry(data, dict(header, location="lfh"), ranges)
            got["origin"] = "lfh"
            if got["grade"] == UNKNOWN or total + len(got["payload"]) > MAX_TOTAL:
                result["failures"].append({"name": got["name"], "reason": got["reason"] or "해제 상한 초과"})
                continue
            total += len(got["payload"])
            result["entries"].append(got)
            resynced_here.add(got["name"])

    if use_cd:
        directory = scan_central_directory(data[:content_end] if content_end < len(data) else data, ranges)
        located = locate_cd_entries(data, directory, known, ranges)
        result["cd"].update(records=len(directory["records"]), eocd=directory["eocd"], declared=directory["declared"],
                            located=len(located), candidates=sum(1 for e in located if e["location"] == "candidate"))
        claimed += [(r["cd_offset"], r["cd_end"]) for r in directory["records"]]
        present = {e["name"]: e for e in result["entries"]}
        for entry in located:
            already = present.get(entry["name"])
            if already is not None and already["grade"] == COMPLETE:
                continue                                  # 팀 모듈이 목차로 이미 완전 복구함
            got = recover_cd_entry(data, entry, ranges)
            claimed.append((entry["header_offset"], entry["data_offset"] + entry["compressed_size"]))
            if already is not None:
                # 팀 모듈이 앞부분을 이미 꺼낸 엔트리: 앞부분은 그대로 두고, 손상 뒤쪽 재동기화 결과만 붙인다.
                if got["grade"] == COMPLETE:
                    already.update(grade=COMPLETE, crc_verified=True, payload=got["payload"], location="crc")
                    result["cd"]["complete"] += 1
                elif got.get("segments"):
                    already["segments"] = got["segments"]
                continue
            if got["grade"] == UNKNOWN or total + len(got["payload"]) > MAX_TOTAL:
                result["failures"].append({"name": got["name"], "reason": got["reason"] or "해제 상한 초과"})
                continue
            total += len(got["payload"])
            result["cd"]["complete"] += got["grade"] == COMPLETE
            result["entries"].append(got)
    else:
        located = []

    # 본문 section: 기존 텍스트는 base 에 있다. 여기서는 엔트리별 재료와 재동기화 결과를 모은다.
    by_name = {}
    for entry in result["entries"]:
        by_name.setdefault(entry["name"], entry)
    lfh_extra = {"elements": {}, "fragments": {}, "report": []}
    if use_resync and ranges:
        complete = {e["name"] for e in result["entries"] if e["grade"] == COMPLETE}
        lfh_headers = [h for h in headers if h["name"] in known]
        lfh_extra = D.resync_sections(data, lfh_headers, ranges, skip=complete | resynced_here, keep_bytes=True)
    reports = {r["name"]: r for r in lfh_extra["report"]}
    for name in sorted((n for n in set(by_name) | set(lfh_extra["elements"]) if D.SECTION_RE.match(n)),
                       key=lambda n: int(D.SECTION_RE.match(n).group(1))):
        entry = by_name.get(name)
        section = {"origin": entry["origin"] if entry else "lfh", "grade": entry["grade"] if entry else UNKNOWN,
                   "crc_verified": bool(entry and entry["crc_verified"]),
                   "location": entry["location"] if entry else "lfh",
                   "payload": entry["payload"] if entry and entry["grade"] in (COMPLETE, PARTIAL) else b"",
                   "resync_elements": list(lfh_extra["elements"].get(name, [])),
                   "resync_fragments": list(lfh_extra["fragments"].get(name, [])),
                   "resync_flow": [], "report": reports.get(name)}
        if section["report"]:                                      # 로컬 헤더가 산 본문의 재동기화 구간
            for seg in section["report"]["segments"]:
                if seg.get("out") is not None and seg.get("kind") != "prefix":
                    section["resync_flow"] += flow_paragraphs(seg["out"], seg["known"])
                if not keep_bytes:
                    seg.pop("out", None)
                    seg.pop("known", None)
        if entry and entry.get("segments") and use_resync:
            segments = [s for s in entry["segments"] if s["kind"] != "prefix"]
            for seg in segments:
                elements = D.known_text_elements(seg["out"], seg["known"])
                covered = []
                for m in D.T_OPEN.finditer(seg["out"]):
                    close = seg["out"].find(b"</" + m.group(1) + b"t>", m.end())
                    if close >= 0 and seg["known"].find(b"\x00", m.start(), close) == -1:
                        covered.append((m.start(), close))
                fragments = [t for _, t in D.known_text_fragments(seg["out"], seg["known"], covered)]
                section["resync_flow"] += flow_paragraphs(seg["out"], seg["known"])
                if entry["location"] == "candidate":   # 위치가 확정되지 않았으면 요소도 조각 등급으로 낮춘다
                    section["resync_fragments"] += [t for _, t in elements] + fragments
                else:
                    section["resync_elements"] += [t for _, t in elements]
                    section["resync_fragments"] += fragments
            section["report"] = {"name": name, "segments": [
                {k: v for k, v in s.items() if keep_bytes or k not in ("out", "known")} | {
                    "output_bytes": len(s["out"]), "known_bytes": s["known"].count(1)} for s in entry["segments"]]}
        result["sections"][name] = section

    if use_orphan and ranges:
        # 선택 기능(기본 꺼짐): 이득이 작고(실측 합산 +1%p 미만) 문서당 수십 초가 걸릴 수 있다.
        started = time.perf_counter()
        result["orphan"] = orphan_scan(data, claimed, ranges, content_end)
        result["orphan"]["seconds"] = round(time.perf_counter() - started, 3)

    preview = by_name.get(PREVIEW_TEXT)
    if preview and preview["grade"] == COMPLETE:
        result["preview"] = {"text": decode_preview(preview["payload"]), "origin": preview["origin"]}
    for entry in result["entries"]:
        entry.pop("segments", None)
        entry.pop("header", None)
    return result


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    data = Path(sys.argv[1]).read_bytes()
    result = recover(data)
    print(f"{sys.argv[1]}  ({len(data):,} B)  손상 구간 {'알고 있음' if result['ranges_known'] else '모름'}")
    cd = result["cd"]
    print(f"  목차: 레코드 {cd['records']}개 (EOCD {'온전' if cd['eocd'] else '없음'}), 로컬 헤더를 잃은 엔트리 "
          f"{cd['located']}개를 찾음 → CRC 확인 {cd['complete']}개, 위치 후보 {cd['candidates']}개")
    for entry in result["entries"]:
        print(f"  [{entry['grade']:<8}] {entry['origin']:<3} CRC {'O' if entry['crc_verified'] else '-'} "
              f"{len(entry['payload']):>11,} B  {entry['name']}")
    for name, section in result["sections"].items():
        print(f"  본문 {name}: {section['grade']} / 재동기화 요소 {len(section['resync_elements'])}개, "
              f"조각 {len(section['resync_fragments'])}개")
    orphan = result["orphan"]
    print(f"  떠돌이 블록: 구간 {orphan['segments']}개, 요소 {len(orphan['elements'])}개, 조각 {len(orphan['fragments'])}개")
    for failure in result["failures"]:
        print(f"  실패: {failure['name']} — {failure['reason']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
