"""
orphan_scan.py — 주인 없는 평문 구간에서 본문 section 찾기 (M3)

지금까지는 엔트리의 위치를 로컬 헤더나 목차(중앙 디렉터리)로 알아냈다. 둘 다 암호화된 엔트리는 어디 있는지 몰라서,
뒤쪽에 평문으로 남은 압축 데이터가 있어도 쓰지 못했다. 여기서는 위치를 모르는 채로 평문 구간을 직접 훑는다.
원본·라벨·키는 보지 않는다.

    1. 주인 없는 평문 구간   전체 평문에서 '이미 아는 엔트리'(헤더나 목차로 찾은 것)와 목차가 차지한 범위를 뺀 나머지.
                             이런 구간은 헤더가 암호화된 엔트리의 뒷부분이다.
    2. 새 블록 찾기          구간 안의 모든 비트 위치에서 deflate 블록이 시작한다고 보고 풀어 본다 (deflate_resync.resync).
                             앞부분이 암호화돼 허프만 표가 없으므로 '이어 풀기'는 쓸 수 없다.
    3. 끝                    구간의 끝이 다음 엔트리의 헤더(또는 목차)면 → 스트림이 정확히 거기서 끝나야 인정한다
                             구간의 끝이 다음 암호화 구간이면      → 거기까지 오류 없이 풀려야 인정한다
    4. section 인지          이름을 모르므로 내용으로 본다. 두 경우가 있다.
         처음부터   헤더만 암호화되고 데이터는 처음부터 평문인 엔트리. 구멍 없이 '<?xml' 부터 풀린다. (from_start = True)
                    맨 위 요소가 section(<hs:sec>)이면 section 으로 본다.
                    스트림 끝까지 풀리고 XML 전체가 오류 없이 읽히면 온전한 section 이다 (whole = True).
                    다음 암호화 구간에서 끊기면 section 의 앞부분이다 (부분손상 엔트리와 같은 상태).
         조각       엔트리의 중간부터 풀린 것. 값이 나온 부분에 section 에만 나오는 낱말이
                    SECTION_WORDS 중 MIN_WORDS 종류 이상 있고, 다른 XML 의 표식(OTHER_MARKS)이 없어야 한다.
                    (조각에서는 낱말도 토막 나 있어서 'vertRelTo' 대신 'RelT' 처럼 짧은 토막으로 찾는다)

반환하는 조각의 형식은 extractor.find_fragments 와 같다. name 은 UNNAMED, method 는 "주인 없는 구간".
run_end 는 훑은 구간의 끝, data_offset 은 풀기 시작한 바이트 위치다.
from_start 가 True 인 것은 구멍이 없는 XML(또는 그 앞부분)이다 (CRC 는 헤더에 있어서 확인하지 못한다).
"""
import sys
from pathlib import Path
from xml.parsers import expat

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "modules" / "common"))
from deflate_resync import resync, UNKNOWN, MIN_RUN      # noqa: E402

UNNAMED = "(이름 모름: section 으로 보임)"
METHOD = "주인 없는 구간"
SCAN_LIMIT = 65536           # 구간 하나에서 시작 지점을 찾아 훑는 바이트 수의 상한
SECTION_WORDS = (b"segarray", b"textpos", b"vertpos", b"vertsize", b"textheight", b"horzpos", b"horzsize",
                 b"hp:run", b"hp:t>", b"hp:p ", b"pageBreak", b"umnB", b"cellAddr", b"hp:tc",
                 b"RelT", b"zOrder", b"dropcap", b"AndSO", b"AsCha", b"repeatH", b"Wrap=", b"Flow=", b"TOP_AND", b"numberingType")
OTHER_MARKS = (b"<hh:", b"</hh:", b"<opf:", b"<ha:", b"<hv:", b"<config:", b"<odf:", b"<dc:", b"<rdf:", b"<hm:",
               b"fontface", b"fontRef", b"hangul=", b"latin=", b"hanja=")  # xmlns:hh="..." 같은 선언은 표식으로 보지 않는다
MIN_WORDS = 2
CENTRAL_SIG = b"PK\x01\x02"


def subtract(start, end, taken):
    """[start, end) 에서 taken 의 구간들을 뺀 나머지 목록"""
    runs, cursor = [], start
    for t_start, t_end in sorted(taken):
        if t_end <= cursor or t_start >= end:
            continue
        if t_start > cursor:
            runs.append((cursor, t_start))
        cursor = max(cursor, t_end)
    if cursor < end:
        runs.append((cursor, end))
    return runs


def orphan_runs(data, judged):
    """주인 없는 평문 구간 목록 [(시작, 끝, 끝이 스트림의 끝인가)]. 암호화 구간을 모르는 문서면 빈 목록."""
    info = judged["footer"]
    if info is None or info["ranges"] is None:
        return []
    content_end = info.get("content_end", len(data))
    known = judged["entries"] + judged["headerless"]
    spans = [(e["header_offset"], e["data_offset"] + e["compressed_size"]) for e in known]
    stream_ends = {e["header_offset"] for e in known}
    if judged["directory"] is not None:
        spans.append((judged["directory"]["start"], content_end))
        stream_ends.add(judged["directory"]["start"])
    runs = []
    for a, b in subtract(0, content_end, [tuple(r) for r in info["ranges"]] + spans):
        cut = data.find(CENTRAL_SIG, a, b)               # 읽지 못한 목차가 평문으로 남아 있으면 그 앞까지만 본다
        at_end = b in stream_ends
        if cut != -1:
            b, at_end = cut, True
        if b - a >= MIN_RUN:
            runs.append((a, b, at_end))
    return runs


def section_words(piece):
    """값이 나온 부분에서 찾은 section 낱말의 종류 수. 다른 XML 의 표식이 있으면 0."""
    known = b"\x00".join(part for part in piece.split(bytes([UNKNOWN])) if part)
    if any(mark in known for mark in OTHER_MARKS):
        return 0
    return sum(1 for word in SECTION_WORDS if word in known)


def read_start(piece):
    """구멍 없이 '<?xml' 로 시작하는 조각이면 (맨 위 요소의 이름(접두사 제외), XML 전체가 오류 없이 읽혔는가)를,
    아니면 None 을 돌려준다. 중간에서 끊긴 XML 이어도 맨 위 요소는 읽힌다."""
    if UNKNOWN in piece or not piece.lstrip(b"\xef\xbb\xbf \r\n\t").startswith(b"<?xml"):
        return None
    root = []
    parser = expat.ParserCreate()
    parser.StartElementHandler = lambda name, attrs: root.append(name.rsplit(":", 1)[-1]) if not root else None
    complete = True
    try:
        parser.Parse(piece, True)
    except expat.ExpatError:
        complete = False
    return (root[0], complete) if root else None


def scan(data, judged, scan_limit=None):
    """주인 없는 평문 구간을 훑어 section 으로 보이는 조각을 찾는다. 반환: 조각 목록 (picked/lines/chars 는 붙이지 않는다)"""
    fragments = []
    for a, b, at_end in orphan_runs(data, judged):
        found = resync(data[a:b], at_stream_end=at_end, scan_limit=SCAN_LIMIT if scan_limit is None else scan_limit)
        if found is None:
            continue
        piece = found["data"]
        words = section_words(piece)
        start = read_start(piece) if found["start_bit"] % 8 == 0 else None
        from_start = start is not None
        whole = from_start and found["finished"] and start[1]
        if from_start:
            is_section = start[0] == "sec" and (whole or not found["finished"])   # 끝까지 풀렸는데 XML 이 깨져 있으면 믿지 않는다
        else:
            is_section = words >= MIN_WORDS
        fragments.append({"name": UNNAMED, "method": METHOD, "offset": a, "start_bit": found["start_bit"], "data": piece,
                          "known": len(piece) - piece.count(UNKNOWN), "finished": found["finished"],
                          "run_end": b, "data_offset": a + found["start_bit"] // 8,
                          "section_words": words, "from_start": from_start, "whole": whole,
                          "root": start[0] if from_start else None, "is_section": is_section})
    return fragments
