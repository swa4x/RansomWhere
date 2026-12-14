"""
damage_probe.py — 손상 구간 자체 계산 (M3, 패밀리 구분 없음)

패밀리 판별(identify)이 손상 구간을 알려 주지 못하는 문서에서, 피해 파일만 보고 손상 구간을 계산한다.
원본·라벨·패턴 설정은 쓰지 않는다.

쉬운 설명
    목록표(Central Directory)와 이름표(로컬 헤더)로 서랍(엔트리)을 모두 찾는다.
    서랍마다 내용 검사표(CRC-32)가 맞으면 "깨끗함".
    안 맞는 글 서랍(XML)은 앞에서부터 풀어 가다가 글자가 깨지기 시작하는 곳을 찾고(손상 시작),
    그 뒤로 건너뛰며 다시 글자가 제대로 풀리는 곳을 찾는다(손상 끝).
    글이 아닌 서랍(이미지)은 안쪽 어디가 깨졌는지 알 수 없어 서랍 전체를 "모름"으로 둔다.

방법
    1. 엔트리 단위   CRC-32 확인 → clean / damaged
    2. 헤더 단위     목차에는 있는데 로컬 헤더가 읽히지 않으면 그 헤더 자리를 손상으로 본다
    3. 엔트리 내부   DEFLATE 로 압축된 UTF-8 XML 만.
                     시작: 앞에서 256 B 씩 풀면서 XML 문법·UTF-8·"스트림 시작보다 앞을 가리키는 복사"를 검사한다.
                           처음 걸리는 토막의 시작에서 여유(START_MARGIN)만큼 앞을 손상 시작으로 잡는다.
                     끝:   (가) 끝 맞춤: 후보 지점에서 재동기화해 엔트리 끝까지 풀고, 원본 크기에서 거꾸로 세어 절대
                                위치를 정한 뒤, 앞부분 출력을 창(32 KB)에 채워 다시 푼다. 확정 바이트가 XML 로 말이
                                되는 가장 앞 지점 + 여유(END_MARGIN) 를 손상 끝으로 잡는다.
                           (나) 그게 안 되면 엄격히 검증되는 블록 머리(dynamic)를 찾아 거기를 손상 끝으로 잡는다.
                           (다) 둘 다 없으면 엔트리 끝까지 손상으로 본다.
                     한 엔트리 안에 손상이 여러 곳이면 첫 손상 시작부터 마지막 손상 끝까지를 한 구간으로 묶는다
                     (사이의 멀쩡한 부분은 위치를 확인할 방법이 없어 쓰지 않는다. 블록 머리가 있으면 예외).
    계산한 구간은 실제보다 넓게 잡는다(보수적). 좁게 잡으면 쓰레기 글자가 복구 결과에 섞이기 때문이다.

한계
    무압축 엔트리와 글이 아닌 압축 엔트리(이미지)는 내부 위치를 계산하지 못한다(전체를 손상으로 표시).
    우연히 글자처럼 보이는 손상 바이트가 여유보다 길게 이어지면 구간을 좁게 잡을 수 있다(평가에서 오추출로 측정).
"""
import re
import zlib
from xml.parsers import expat

import deflate_resync as D

TEXT_EXT = (".xml", ".hpf", ".rdf")
STEP = 256                  # 한 번에 푸는 출력 바이트 수 (검사 단위)
START_MARGIN = 128          # 손상 시작을 이만큼(압축 바이트) 앞당겨 잡는다
END_MARGIN = 128            # 손상 끝을 이만큼 늦춰 잡는다
FIRST_JUMP = 64             # 손상 끝을 찾을 때 처음 건너뛰는 거리
PRECISION = 16              # 손상 끝 이분 탐색 정밀도 (압축 바이트)
MIN_KNOWN_RATIO = 0.5       # 끝 맞춤 검증: 앞쪽 CHECK_SPAN 출력 중 확정 바이트가 이 비율 이상이어야 믿는다
CHECK_SPAN = 2048           # (재시작 직후 출력이 대부분 '모름'이면 손상 바이트를 걸러낼 근거가 없으므로 받아들이지 않는다)
MAX_ENTRY_OUTPUT = 64 * 1024 * 1024
CONTROL = re.compile(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]")
RUN = re.compile(rb"\x01+")
TAG = re.compile(rb"<[^<>]*>")
GOOD_TAG = re.compile(rb"<(?:/?[A-Za-z_][\w:.\-]*(?:\s+[A-Za-z_][\w:.\-]*=\"[^\"<]*\")*\s*/?|\?[^<>]*\?|!--[^<>]*--)>")
DOUBLE_OPEN = re.compile(rb"<[^<>]*<")


def first_bad(out, known, lo=0, lexical=False):
    """out[lo:] 의 확정 바이트 가운데 UTF-8 글(lexical=True 면 XML 태그 모양까지)로 볼 수 없는 첫 위치. 없으면 -1."""
    view_known = bytes(known[lo:])
    view_out = bytes(out[lo:])
    for run in RUN.finditer(view_known):
        piece = view_out[run.start():run.end()]
        hit = CONTROL.search(piece)
        limit = hit.start() if hit else len(piece)
        skip = 0
        while skip < min(3, limit) and piece[skip] & 0xC0 == 0x80:   # 토막 앞에서 잘린 멀티바이트 문자는 떼어 낸다
            skip += 1
        try:
            piece[skip:limit].decode("utf-8")
        except UnicodeDecodeError as error:
            at = skip + error.start
            if not (limit == len(piece) and len(piece) - at <= 3 and "unexpected end" in error.reason):
                return lo + run.start() + at
        if hit:
            return lo + run.start() + hit.start()
        if lexical:
            double = DOUBLE_OPEN.search(piece)
            if double:
                return lo + run.start() + double.start()
            for tag in TAG.finditer(piece):
                if not GOOD_TAG.fullmatch(tag.group()):
                    return lo + run.start() + tag.start()
    return -1


def _decode_checked(buf, pos, end_bit, block, strict=False):
    """pos 부터 STEP 씩 풀면서 검사한다.

    strict=True 는 엔트리 맨 앞에서 시작할 때 쓴다. 이때는 모든 출력이 확정이어야 하고(모르는 바이트 = 스트림
    시작보다 앞을 가리키는 복사 = 손상), 출력이 XML 문법에 맞는지도 함께 본다(가장 민감한 검사).
    반환: (결과, 마지막으로 깨끗했던 비트 위치, 그때의 블록, 깨끗한 출력 bytes)
        결과  'final' 엔트리 끝까지 깨끗함 / 'truncated' 입력 끝까지 깨끗함 / 'bad' 깨진 곳을 만남
    """
    out, known = bytearray(D.WINDOW), bytearray(D.WINDOW)
    clean_pos, clean_block, checked = pos, block, D.WINDOW
    if block is None:                                           # 블록 머리는 엄격히 검증되므로 표는 미리 확보해 둔다
        status, first = D.parse_block_header(buf, pos, end_bit)
        if status == "ok" and first["kind"] != 0:
            clean_block = first
    parser = expat.ParserCreate() if strict else None
    while True:
        status, stop, carry, _ = D.decode_from(buf, pos, end_bit, block, out, known, len(out) + STEP)
        bad = status == "invalid" or first_bad(out, known, max(D.WINDOW, checked - 3), lexical=not strict) != -1
        if strict and not bad:
            bad = known.find(b"\x00", checked) != -1
            if not bad:
                try:
                    parser.Parse(bytes(out[checked:]), status == "final")
                except expat.ExpatError:
                    bad = True
        if bad or len(out) - D.WINDOW > MAX_ENTRY_OUTPUT:
            return "bad", clean_pos, clean_block, bytes(out[D.WINDOW:checked])
        checked = len(out)
        if status in ("final", "truncated"):
            return status, stop, carry, bytes(out[D.WINDOW:checked])
        clean_pos, clean_block, pos, block = stop, carry, stop, carry


def _tail_ok(buf, byte, csize, block, prefix, usize):
    """byte 에서 재동기화해 엔트리 끝까지 풀었을 때, 끝 맞춤으로 정한 위치에서 내용이 XML 로 말이 되는가."""
    end_bit = csize * 8
    sync = D.resync_point(buf, byte * 8, end_bit, block["tables"])
    if sync is None:
        return False
    limit = min(usize + 1024, MAX_ENTRY_OUTPUT)
    status, stop, _, _, out, _known = D._run(buf, sync, end_bit, block, limit)
    if status != "final" or (stop + 7) >> 3 != csize:
        return False
    position = usize - len(out)
    if position < len(prefix) or position - D.WINDOW >= len(prefix):
        return False                                # 위치가 앞부분과 겹치거나, 창에 채울 확정 데이터가 없음(검증 불가)
    low = max(0, position - D.WINDOW)
    window = [(low - (position - D.WINDOW), prefix[low:])]
    status, _, _, _, out, known = D._run(buf, sync, end_bit, block, limit, window)
    if status != "final":
        return False
    span = min(len(out), CHECK_SPAN)
    if span == 0 or known[:span].count(1) < span * MIN_KNOWN_RATIO:
        return False
    return first_bad(out, known, 0, lexical=True) == -1


def _find_tail(buf, bad_byte, csize, block, prefix, usize):
    """끝 맞춤이 성립하는 가장 앞 재시작 바이트. 없으면 None"""
    if block is None or block["kind"] == 0 or not usize or not prefix:
        return None
    low, jump, high = bad_byte, FIRST_JUMP, None
    while low + jump < csize:
        if _tail_ok(buf, low + jump, csize, block, prefix, usize):
            high = low + jump
            break
        low, jump = low + jump, jump * 2
    if high is None:
        return None
    while high - low > PRECISION:
        middle = (low + high) // 2
        if _tail_ok(buf, middle, csize, block, prefix, usize):
            high = middle
        else:
            low = middle
    return high


def probe_text_entry(data, entry):
    """DEFLATE 로 압축된 UTF-8 XML 엔트리 안의 손상 구간(엔트리 기준 압축 바이트)을 계산한다.

    반환: {"holes": [(시작, 끝)], "end_by": 손상 끝을 정한 방법 목록, "note": 설명}
    """
    start, csize = entry["data_offset"], entry["compressed_size"]
    end = min(start + csize, len(data))
    have = end - start
    buf = data[start:end] + bytes(csize - have + 16)
    end_bit = have * 8
    usize = entry.get("original_size") or 0
    holes, end_by = [], []
    result, clean_pos, block, prefix = _decode_checked(buf, 0, end_bit, None, strict=True)
    if result == "final":
        return {"holes": [], "end_by": [], "note": "풀리는 동안 깨진 곳을 찾지 못함 (CRC 는 불일치)"}
    hole_start = max(0, (clean_pos >> 3) - START_MARGIN)
    if result == "truncated" or have < csize:
        return {"holes": [(hole_start, csize)], "end_by": ["entry_end"], "note": "꼬리 손상 또는 파일이 잘림"}
    bad_byte = (clean_pos >> 3) + 1
    tail = _find_tail(buf, bad_byte, csize, block, prefix, usize)
    if tail is not None:
        hole_end = min(csize, tail + END_MARGIN)
        return {"holes": [(hole_start, hole_end)], "end_by": ["tail_anchor"], "note": ""}
    # 검증되는 블록 머리에서 다시 시작한다. 그 머리부터 엔트리 끝까지 정상 종료하는 경우만 받아들인다.
    # (중간에서 다시 깨지는 구간은 어디부터 깨졌는지 확인할 근거가 약해 쓰지 않는다.)
    limit = min(usize + 1024, MAX_ENTRY_OUTPUT) if usize else MAX_ENTRY_OUTPUT
    for pos, _block in D.find_dynamic_headers(buf, bad_byte * 8, end_bit):
        result, stop, _, clean = _decode_checked(buf, pos, end_bit, None)
        if result != "final" or (stop + 7) >> 3 != csize:
            continue
        position = usize - len(clean) if usize else -1
        verified = False
        if position >= len(prefix) and position - D.WINDOW < len(prefix):     # 앞부분을 창에 채워 한 번 더 확인
            low = max(0, position - D.WINDOW)
            status, _, _, _, out, known = D._run(buf, pos, end_bit, None, limit,
                                                 [(low - (position - D.WINDOW), prefix[low:])])
            if status != "final" or first_bad(out, known, 0, lexical=True) != -1:
                continue
            verified = True
        elif usize and position < len(prefix):
            continue                                             # 크기가 맞지 않음
        holes.append((hole_start, pos >> 3))
        end_by.append("block_header" if verified else "block_header_unverified")   # 뒤쪽: 앞부분과 대조하지 못함
        break
    else:
        holes.append((hole_start, csize))
        end_by.append("entry_end")
    merged = []
    for a, b in sorted(holes):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return {"holes": merged, "end_by": end_by, "note": ""}


def entry_is_clean(data, entry):
    """엔트리를 풀어 크기와 CRC-32 가 맞는지 확인한다."""
    start, end = entry["data_offset"], entry["data_offset"] + entry["compressed_size"]
    if end > len(data):
        return False
    body = data[start:end]
    if entry["method"] == 8:
        try:
            engine = zlib.decompressobj(-15)
            body = engine.decompress(body, min(entry["original_size"], MAX_ENTRY_OUTPUT) + 1)
        except zlib.error:
            return False
    return len(body) == entry["original_size"] and (zlib.crc32(body) & 0xFFFFFFFF) == entry["crc32"]


def probe(data, entries, lost_headers=()):
    """엔트리 목록 → 계산한 손상 구간.

    entries       [{name, header_offset, data_offset, compressed_size, original_size, crc32, method, ...}]
                  (로컬 헤더로 찾은 것 + 목차로 찾은 것. engine 이 만들어 넘긴다)
    lost_headers  [(시작, 끝)] 목차에는 있는데 로컬 헤더가 읽히지 않은 자리
    반환: {"ranges": [(시작, 끝)] 파일 기준, "entries": [{name, state, holes, note}], "counts": {...}}
        state  clean    CRC 확인. 손상 없음
               probed   내부 손상 구간을 계산함
               unknown  손상됐지만 내부 위치를 계산할 수 없음 (엔트리 전체를 손상으로 표시)
    """
    ranges, report = [tuple(r) for r in lost_headers], []
    for entry in entries:
        start, csize = entry["data_offset"], entry["compressed_size"]
        row = {"name": entry["name"], "state": "clean", "holes": [], "note": ""}
        if csize == 0 or entry.get("has_descriptor"):
            report.append(row)
            continue
        if entry_is_clean(data, entry):
            report.append(row)
            continue
        if entry["method"] == 8 and entry["name"].lower().endswith(TEXT_EXT):
            found = probe_text_entry(data, entry)
            if found["holes"]:
                row.update(state="probed", holes=[(start + a, start + b) for a, b in found["holes"]],
                           end_by=found["end_by"], note=found["note"])
            else:
                row.update(state="unknown", holes=[(start, start + csize)], note=found["note"])
        else:
            row.update(state="unknown", holes=[(start, start + csize)],
                       note="글이 아닌 엔트리: 내부 손상 위치를 계산할 수 없음")
        ranges += row["holes"]
        report.append(row)
    merged = []
    for a, b in sorted(r for r in ranges if r[1] > r[0]):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    counts = {state: sum(1 for r in report if r["state"] == state) for state in ("clean", "probed", "unknown")}
    return {"ranges": merged, "entries": report, "counts": counts}
