#!/usr/bin/env python3
"""
deflate_resync.py  (M3 보강: 손상 구간 '뒤'의 DEFLATE 데이터 부분 복구)

기존 복구기(통합본의 extractor.py, 이전 배치의 recover_partial.py)는 손상 지점 '앞'까지만 푼다.
이 모듈은 그 결과를 그대로 받아, 손상 구간 뒤에 남은 압축 데이터를 추가로 해석한다.
기존 파일은 수정하지 않고 import 해서 쓴다(로컬 헤더 탐색, 앞부분 해제, 패밀리 판별과 구간 계산).

패밀리 공통: 복구 원리는 패밀리와 무관하다. 패밀리마다 다른 것은 '손상 구간 목록'뿐이고, 그것은
기존 patterns / identify 가 계산한다. 이 모듈에는 패밀리별 분기가 없다.
    통합본:   extract_resync(data)            ← extractor.extract + identify 가 정한 구간
    이전 배치: recover_bytes_resync(data)      ← recover_partial.recover_bytes + Medusa 푸터

입력은 피해 문서와 '손상 구간 목록' 뿐이다. 정상 원본, 정답, 라벨, 키, 시드는 쓰지 않는다.
손상 구간 목록은 피해 문서 끝의 Medusa 푸터(원본 크기, 간격)로 계산하거나 호출자가 직접 준다
(다른 패밀리는 자기 규칙으로 구간을 계산해 damage_ranges 로 넘기면 된다).
손상 구간을 모르면 이 모듈은 아무것도 추가하지 않는다(기존 결과와 동일).

원본 100개 조사(analyze_deflate_structure.py)로 확인한 사실과 그에 따른 설계
    - Flush Point(빈 stored 블록, 00 00 FF FF)는 0개  -> inflateSync 방식은 구현하지 않음
    - 사전 없이 독립적으로 풀리는 블록 경계도 본문 XML 에서 0개  -> '독립 블록 해제'는 구현하지 않음
    - 본문 XML 의 83 %는 블록이 1개뿐  -> 블록 경계를 찾는 것만으로는 재시작 지점이 거의 없음
    - 대신 블록 '안'에서 재시작할 수 있음이 확인됨:
        (a) 블록 머리의 허프만 표가 손상 전에 읽혔다면, 손상 구간 뒤에서도 같은 표로 토큰을 읽을 수 있다.
        (b) 허프만 부호는 자기 동기화된다: 손상 직후 연속한 48개 비트 위치에서 각각 읽기 시작하면
            곧 모두 같은 토큰 경계로 합쳐진다. 48비트 안에는 진짜 토큰 경계가 반드시 하나 있으므로
            합쳐진 지점은 진짜 경계다.
        (c) 손상 구간에서 만들어졌을 출력은 알 수 없으므로, 그 부분을 복사해 오는 바이트는 '미확정'으로
            표시하고 버린다. 리터럴과, 확정된 바이트만 복사한 바이트만 '확정'이다.
        (d) 스트림이 엔트리 끝에서 정상 종료하면 로컬 헤더의 원본 크기로 절대 위치를 알 수 있어
            손상 전 앞부분을 사전(window)으로 다시 쓸 수 있다(끝 고정, end-anchored).

Python 표준 zlib 은 블록 중간에서 시작하거나 '미확정' 바이트를 추적할 수 없으므로,
이 기능에 한해 작은 순수 Python inflate 를 쓴다(정상 스트림 해제는 계속 zlib/기존 함수 사용).

결과의 신뢰 등급
    complete  : 기존과 동일. 크기 + CRC32 일치 (검증됨)
    partial   : 기존과 동일. 손상 앞부분 (미검증)
    resync    : 이 모듈이 추가. 손상 뒤에서 확정된 바이트만으로 만든 결과 (CRC 검증 불가, 미검증)
                - 요소(element): 여는 태그부터 닫는 태그까지 모든 바이트가 확정된 hp:t
                - 조각(fragment): 확정 바이트로만 이뤄진 문자 데이터 토막 (요소 경계는 확인 못 함)

실행 (프로젝트 루트 HWPX-Recovery 에서)
    python3 modules/m3_recovery/deflate_resync.py dataset/sim_medusa_v4/<피해파일>.hwpx
"""

import argparse
import html
import re
import sys
from pathlib import Path
from xml.etree import ElementTree

# 이 모듈은 두 프로젝트 배치에서 모두 쓰인다. 핵심(재동기화)은 어느 쪽에도 의존하지 않고,
# 아래는 '문서 단위 연결'에만 쓰는 기존 기능이다. 있는 것만 불러온다.
#   통합본(모으기)       modules/common/hwpx_core.find_entries, common/identify, m3_recovery/extractor
#   HWPX-Recovery(이전)  m3_recovery/recover_partial, m2_detector/hwpx_core.read_footer
_HERE = Path(__file__).resolve().parent
for _folder in (_HERE, _HERE.parent / "m2_detector", _HERE.parent / "common"):
    if _folder.is_dir() and str(_folder) not in sys.path:
        sys.path.insert(0, str(_folder))
try:                                                   # HWPX-Recovery(이전) 배치
    from recover_partial import parse_header, recover_bytes, text_elements  # noqa: E402
    from hwpx_core import encrypted_ranges, read_footer  # noqa: E402
except ImportError:
    parse_header = recover_bytes = text_elements = encrypted_ranges = read_footer = None
try:                                                   # 통합본(모으기) 배치
    from hwpx_core import find_entries  # noqa: E402
except ImportError:
    find_entries = None

LOCAL_SIG = b"PK\x03\x04"
SECTION_RE = re.compile(r"^Contents/section(\d+)\.xml$")
WINDOW = 32768
MAX_OUTPUT = 256 * 1024 * 1024
SYNC_SPAN = 48                      # 토큰 1개의 최대 비트 수 (15+5+15+13)
SYNC_MAX_STEPS = 200_000
MIN_HEADER_SEGMENT = 256            # 헤더 탐색으로 시작한 구간이 받아들여지려면 최소 이만큼 출력

LBASE = [3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31, 35, 43, 51, 59, 67, 83, 99, 115, 131,
         163, 195, 227, 258]
LEXT = [0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0]
DBASE = [1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193, 257, 385, 513, 769, 1025, 1537, 2049,
         3073, 4097, 6145, 8193, 12289, 16385, 24577]
DEXT = [0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12, 13, 13]
CL_ORDER = [16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15]
KRAFT7 = [0, 64, 32, 16, 8, 4, 2, 1]        # 부호 길이 부호(최대 7비트)의 Kraft 합 계산용
_from_bytes = int.from_bytes


# ------------------------------------------------------------ 허프만 표
def build_table(lens):
    """부호 길이 목록 -> (조회표, 마스크, 불완전 여부). 과다 할당이면 None.

    조회표[입력 하위 비트] = (기호 << 4) | 부호 길이.  0 은 '없는 부호'.
    """
    maxb = max(lens) if lens else 0
    if maxb == 0:
        return [0], 0, True
    count = [0] * (maxb + 1)
    for length in lens:
        count[length] += 1
    count[0] = 0
    left = 1
    for bits in range(1, maxb + 1):
        left = (left << 1) - count[bits]
        if left < 0:
            return None
    code, next_code = 0, [0] * (maxb + 2)
    for bits in range(1, maxb + 1):
        code = (code + count[bits - 1]) << 1
        next_code[bits] = code
    size = 1 << maxb
    table = [0] * size
    for sym, length in enumerate(lens):
        if length:
            c = next_code[length]
            next_code[length] += 1
            rev = int(format(c, "0%db" % length)[::-1], 2)
            table[rev::1 << length] = [(sym << 4) | length] * (size >> length)
    return table, size - 1, left > 0


def _tables(lit_lens, dist_lens):
    """zlib 과 같은 기준으로 표를 만든다. 받아들일 수 없으면 None."""
    if len(lit_lens) <= 256 or lit_lens[256] == 0:
        return None                                   # 블록 끝 부호가 없음
    lit = build_table(lit_lens)
    if lit is None or (lit[2] and max(lit_lens) != 1):
        return None
    dist = build_table(dist_lens)
    if dist is None or (dist[2] and max(dist_lens, default=0) > 1):
        return None
    return lit[0], lit[1], dist[0], dist[1]


# fixed 블록의 거리 부호는 5비트 32개로 완전하다(30, 31 은 해석 단계에서 오류 처리).
_FIXED = _tables([8] * 144 + [9] * 112 + [7] * 24 + [8] * 8, [5] * 32)


def parse_dynamic(buf, pos, end_bit):
    """dynamic 블록 머리(HLIT 부터)를 읽는다. 반환: ('ok', 표, 본문 시작 비트) / ('invalid'|'truncated', None, pos)"""
    w = _from_bytes(buf[pos >> 3:(pos >> 3) + 11], "little") >> (pos & 7)
    nlen, ndist, ncode = (w & 31) + 257, ((w >> 5) & 31) + 1, ((w >> 10) & 15) + 4
    if nlen > 286 or ndist > 30:
        return ("truncated" if pos + 14 > end_bit else "invalid"), None, pos
    cl = [0] * 19
    x = w >> 14
    for i in range(ncode):
        cl[CL_ORDER[i]] = x & 7
        x >>= 3
    p = pos + 14 + 3 * ncode
    built = build_table(cl)
    if built is None or built[2]:
        return ("truncated" if p > end_bit else "invalid"), None, pos
    cl_tab, cl_mask = built[0], built[1]
    lens, total = [], nlen + ndist
    while len(lens) < total:
        w = _from_bytes(buf[p >> 3:(p >> 3) + 3], "little") >> (p & 7)
        e = cl_tab[w & cl_mask]
        if not e:
            return ("truncated" if p > end_bit else "invalid"), None, pos
        length, sym = e & 15, e >> 4
        p += length
        w >>= length
        if sym < 16:
            lens.append(sym)
        elif sym == 16:
            if not lens:
                return ("truncated" if p > end_bit else "invalid"), None, pos
            lens.extend([lens[-1]] * (3 + (w & 3)))
            p += 2
        elif sym == 17:
            lens.extend([0] * (3 + (w & 7)))
            p += 3
        else:
            lens.extend([0] * (11 + (w & 127)))
            p += 7
        if p > end_bit:
            return "truncated", None, pos
    if len(lens) > total:
        return "invalid", None, pos
    tables = _tables(lens[:nlen], lens[nlen:])
    if tables is None:
        return "invalid", None, pos
    return "ok", tables, p


def parse_block_header(buf, pos, end_bit):
    """블록 머리를 읽는다. 반환: (상태, 블록 dict 또는 None)"""
    if pos + 3 > end_bit:
        return "truncated", None
    w = buf[pos >> 3] | (buf[(pos >> 3) + 1] << 8)
    w >>= pos & 7
    bfinal, btype = w & 1, (w >> 1) & 3
    pos += 3
    if btype == 3:
        return "invalid", None
    if btype == 0:
        p = (pos + 7) & ~7
        if p + 32 > end_bit:
            return "truncated", None
        byte = p >> 3
        length = buf[byte] | (buf[byte + 1] << 8)
        if length ^ (buf[byte + 2] | (buf[byte + 3] << 8)) != 0xFFFF:
            return "invalid", None
        return "ok", {"kind": 0, "bfinal": bfinal, "body": p + 32, "length": length}
    if btype == 1:
        return "ok", {"kind": 1, "bfinal": bfinal, "body": pos, "tables": _FIXED}
    status, tables, body = parse_dynamic(buf, pos, end_bit)
    if status != "ok":
        return status, None
    return "ok", {"kind": 2, "bfinal": bfinal, "body": body, "tables": tables}


def find_dynamic_headers(buf, from_bit, to_bit):
    """[from_bit, to_bit) 에서 엄격한 검증을 통과하는 dynamic 블록 머리 후보를 차례로 돌려준다.

    1단계 BTYPE=10, HLIT/HDIST 범위  2단계 부호 길이 부호가 완전한 접두 부호인지(Kraft 합)
    3단계 길이 표 전체 해석 + 리터럴/거리 부호 완전성 + 블록 끝 부호 존재 (parse_dynamic)
    """
    first, last = from_bit >> 3, (to_bit + 7) >> 3
    for byte in range(first, last):
        w = _from_bytes(buf[byte:byte + 11], "little")
        for shift in range(8):
            v = w >> shift
            if v & 6 != 4 or (v >> 3) & 31 > 29 or (v >> 8) & 31 > 29:
                continue
            x, k = v >> 17, 0
            for _ in range(((v >> 13) & 15) + 4):
                k += KRAFT7[x & 7]
                x >>= 3
            if k != 128:
                continue
            pos = byte * 8 + shift
            if pos < from_bit or pos + 3 > to_bit:
                continue
            status, tables, body = parse_dynamic(buf, pos + 3, to_bit)
            if status == "ok":
                yield pos, {"kind": 2, "bfinal": v & 1, "body": body, "tables": tables}


# ------------------------------------------------------------ 토큰 해석
def _inflate_block(buf, pos, end_bit, tables, out, known, max_len):
    """허프만 블록 본문을 pos 부터 푼다. 반환: (비트 위치, 'eob'|'truncated'|'invalid'|'limit')

    out 에는 바이트, known 에는 확정 여부(1/0)를 같은 길이로 쌓는다.
    """
    lt, lm, dt, dm = tables
    fb = _from_bytes
    while True:
        w = fb(buf[pos >> 3:(pos >> 3) + 8], "little") >> (pos & 7)
        e = lt[w & lm]
        if not e:
            return pos, "invalid"
        length_bits = e & 15
        sym = e >> 4
        if sym < 256:
            nxt = pos + length_bits
            if nxt > end_bit:
                return pos, "truncated"
            out.append(sym)
            known.append(1)
            pos = nxt
            continue
        if sym == 256:
            nxt = pos + length_bits
            if nxt > end_bit:
                return pos, "truncated"
            return nxt, "eob"
        i = sym - 257
        if i > 28:
            return pos, "invalid"
        eb = LEXT[i]
        length = LBASE[i] + ((w >> length_bits) & ((1 << eb) - 1))
        used = length_bits + eb
        e = dt[(w >> used) & dm]
        if not e:
            return pos, "invalid"
        ds = e >> 4
        if ds > 29:
            return pos, "invalid"
        used += e & 15
        eb = DEXT[ds]
        dist = DBASE[ds] + ((w >> used) & ((1 << eb) - 1))
        nxt = pos + used + eb
        if nxt > end_bit:
            return pos, "truncated"
        n = len(out)
        if dist >= length:
            s = n - dist
            out += out[s:s + length]
            known += known[s:s + length]
        else:
            reps = length // dist + 1
            out += (out[n - dist:] * reps)[:length]
            known += (known[n - dist:] * reps)[:length]
        pos = nxt
        if n > max_len:
            return pos, "limit"


def _next_token(buf, pos, tables):
    """출력 없이 토큰 1개만 건너뛴다. 반환: 다음 비트 위치, 블록 끝이면 -2, 잘못된 부호면 -1"""
    lt, lm, dt, dm = tables
    w = _from_bytes(buf[pos >> 3:(pos >> 3) + 8], "little") >> (pos & 7)
    e = lt[w & lm]
    if not e:
        return -1
    used, sym = e & 15, e >> 4
    if sym < 256:
        return pos + used
    if sym == 256:
        return -2
    i = sym - 257
    if i > 28:
        return -1
    used += LEXT[i]
    e = dt[(w >> used) & dm]
    if not e or (e >> 4) > 29:
        return -1
    return pos + used + (e & 15) + DEXT[e >> 4]


def resync_point(buf, start_bit, end_bit, tables):
    """손상 구간 직후에서 진짜 토큰 경계를 찾는다(허프만 자기 동기화). 못 찾으면 None.

    start_bit 부터 연속 48개 비트 위치를 각각 출발점으로 삼아, 가장 뒤처진 것부터 한 토큰씩 전진시킨다.
    같은 위치에 닿은 출발점은 하나로 합쳐진다. 하나만 남으면 그 위치가 진짜 토큰 경계다.
    (진짜 경계에서 출발한 것은 잘못된 부호를 만나지 않으므로 끝까지 살아남는다.)
    """
    alive = set(range(start_bit, min(start_bit + SYNC_SPAN, end_bit)))
    steps = 0
    while len(alive) > 1 and steps < SYNC_MAX_STEPS:
        pos = min(alive)
        alive.discard(pos)
        nxt = _next_token(buf, pos, tables)
        if nxt >= 0 and nxt + SYNC_SPAN <= end_bit:
            alive.add(nxt)
        elif nxt >= 0:
            return None                     # 합쳐지기 전에 구간이 끝남
        steps += 1
    return alive.pop() if len(alive) == 1 else None


def decode_from(buf, pos, end_bit, block, out, known, max_len):
    """pos 부터 블록을 이어서 푼다. block=None 이면 pos 는 블록 머리다.

    반환: (상태, 멈춘 비트 위치, 진행 중이던 블록 또는 None, 통과한 dynamic 머리 수)
    상태: 'final'(마지막 블록의 끝에 도달) / 'truncated'(입력이 끝남) / 'invalid' / 'limit'
    """
    passed = 0
    while True:
        if block is None:
            status, block = parse_block_header(buf, pos, end_bit)
            if status != "ok":
                return status, pos, None, passed
            if block["kind"] == 2:
                passed += 1
            pos = block["body"]
        if block["kind"] == 0:
            start = pos >> 3
            take = min(block["length"], (end_bit >> 3) - start)
            out += buf[start:start + take]
            known += b"\x01" * take
            if take < block["length"]:
                return "truncated", (start + take) * 8, None, passed
            pos = (start + take) * 8
        else:
            pos, status = _inflate_block(buf, pos, end_bit, block["tables"], out, known, max_len)
            if status in ("truncated", "limit"):       # 둘 다 토큰 경계에서 멈춘 것이라 같은 블록으로 이어 풀 수 있다
                return status, pos, block, passed
            if status != "eob":
                return status, pos, None, passed
        if block["bfinal"]:
            return "final", pos, None, passed
        block = None


def _run(buf, pos, end_bit, block, max_len, window=None):
    out = bytearray(WINDOW)
    known = bytearray(WINDOW)
    if window:                                   # [(창 안 위치, bytes)] : 이미 확정된 앞 데이터
        for offset, piece in window:
            out[offset:offset + len(piece)] = piece
            known[offset:offset + len(piece)] = b"\x01" * len(piece)
    status, stop, carry, passed = decode_from(buf, pos, end_bit, block, out, known, WINDOW + max_len)
    return status, stop, carry, passed, bytes(out[WINDOW:]), bytes(known[WINDOW:])


# ------------------------------------------------------------ 엔트리 단위 재동기화
def utf8_consistent(out: bytes, known: bytes) -> bool:
    """확정 바이트 토막들이 UTF-8 로 말이 되는가 (낡은 허프만 표로 풀린 쓰레기 걸러내기용)."""
    for run in re.finditer(rb"\x01{8,}", known):
        piece = out[run.start():run.end()]
        while piece and piece[0] & 0xC0 == 0x80:      # 앞뒤에서 잘린 멀티바이트 문자는 떼어 낸다
            piece = piece[1:]
        for cut in range(4):
            try:
                piece[:len(piece) - cut].decode("utf-8")
                break
            except UnicodeDecodeError:
                continue
        else:
            return False
    return True


def resync_entry(data: bytes, entry: dict, ranges, text_like: bool = True) -> dict:
    """손상된 DEFLATE 엔트리 1개의 압축 데이터를 손상 구간 사이사이에서 다시 푼다.

    반환 dict
        segments : [{kind, start_bit, stop_bit, status, out, known, position, confirmed}]
            kind      'prefix'(스트림 처음) / 'inblock'(같은 블록 안에서 재동기화) / 'header'(새 블록 머리에서 시작)
            position  원본(압축 해제 후) 안에서의 절대 시작 위치. 모르면 None.
            confirmed 구조적으로 확인됐는가 (마지막 블록임이 확정 / 검증된 블록 머리를 지남 / 엔트리 끝에서 정상 종료)
        holes    : 엔트리 압축 데이터 안의 손상 구간 [(시작, 끝)] (엔트리 기준 바이트)
    """
    start, csize = entry["data_offset"], entry["compressed_size"]
    result = {"segments": [], "holes": []}
    if entry["method"] != 8 or entry["has_descriptor"] or csize <= 0:
        return result
    end = min(start + csize, len(data))
    holes = sorted((max(s, start) - start, min(e, end) - start) for s, e in ranges if s < end and e > start)
    if end < start + csize:
        holes.append((end - start, csize))
    if not holes:
        return result
    result["holes"] = holes
    buf = data[start:end] + bytes(csize - (end - start) + 16)
    usize = entry["original_size"] or None
    max_len = min(usize + 1024 if usize else MAX_OUTPUT, MAX_OUTPUT)

    stretches, cursor = [], 0
    for h_start, h_end in holes:
        if h_start > cursor:
            stretches.append((cursor, h_start))
        cursor = max(cursor, h_end)
    if cursor < csize:
        stretches.append((cursor, csize))

    carry = None
    for a, b in stretches:
        end_bit = b * 8
        segment = None
        if a == 0:
            status, stop, nxt, passed, out, known = _run(buf, 0, end_bit, None, max_len)
            if status in ("final", "truncated"):
                segment = dict(kind="prefix", start_bit=0, position=0, confirmed=True)
        else:
            if carry is not None:
                sync = resync_point(buf, a * 8, end_bit, carry["tables"])
                if sync is not None:
                    status, stop, nxt, passed, out, known = _run(buf, sync, end_bit, carry, max_len)
                    exact_end = status == "final" and (stop + 7) >> 3 == csize
                    confirmed = bool(carry["bfinal"]) or passed > 0 or exact_end
                    ok = status in ("final", "truncated") and (not text_like or utf8_consistent(out, known))
                    if ok and status == "final" and not exact_end:
                        ok = False                                   # 엔트리 끝이 아닌 곳에서 스트림이 끝남
                    if ok and not confirmed:
                        # 손상 구간 안에 블록 경계가 있었을 수 있다. 이 구간에 다른 블록 머리가 보이는데
                        # 지금 해석이 그 머리를 지나가지 않았다면 낡은 표로 푼 것이므로 버린다.
                        if next(find_dynamic_headers(buf, a * 8, end_bit), None) is not None:
                            ok = False
                    if ok:
                        segment = dict(kind="inblock", start_bit=sync, position=None, confirmed=confirmed,
                                       _block=carry)
            if segment is None:
                for pos, block in find_dynamic_headers(buf, a * 8, end_bit):
                    status, stop, nxt, passed, out, known = _run(buf, pos, end_bit, None, max_len)
                    exact_end = status == "final" and (stop + 7) >> 3 == csize
                    if (status == "truncated" and len(out) >= MIN_HEADER_SEGMENT) or exact_end:
                        if not text_like or utf8_consistent(out, known):
                            segment = dict(kind="header", start_bit=pos, position=None, confirmed=True,
                                           _block=None)
                            break
        if segment is None:
            carry = None
            continue
        segment.update(stop_bit=stop, status=status, out=out, known=known, stretch=(a, b))
        result["segments"].append(segment)
        carry = nxt if status == "truncated" else None

    # 끝 고정: 마지막 구간이 엔트리 끝에서 정상 종료했고 원본 크기를 알면 절대 위치가 정해진다.
    segs = result["segments"]
    if segs and usize and segs[-1]["status"] == "final" and segs[-1]["kind"] != "prefix" \
            and (segs[-1]["stop_bit"] + 7) >> 3 == csize:
        last = segs[-1]
        position = usize - len(last["out"])
        prefix = segs[0] if segs[0]["kind"] == "prefix" else None
        prefix_len = len(prefix["out"]) if prefix else 0
        if position >= prefix_len:
            last["position"] = position
            if prefix and position - WINDOW < prefix_len:
                lo = max(0, position - WINDOW)
                window = [(lo - (position - WINDOW), prefix["out"][lo:prefix_len])]
                status, stop, _, _, out, known = _run(
                    buf, last["start_bit"], last["stretch"][1] * 8, last["_block"], max_len, window)
                if status == "final" and len(out) == len(last["out"]):
                    last["out"], last["known"] = out, known
    for seg in segs:
        seg.pop("_block", None)
    return result


# ------------------------------------------------------------ 확정 바이트에서 텍스트 추출
T_OPEN = re.compile(rb"<((?:[A-Za-z_][\w.-]*:)?)t(?:\s[^<>]*)?>")
PREFIX_RE = re.compile(rb"<([A-Za-z_][\w.-]*):")
HANGUL_RE = re.compile(r"[가-힣]")
CHARDATA_RE = re.compile(r"(^|>)([^<>]+)(?=<|$)")


def known_text_elements(out: bytes, known: bytes) -> list:
    """여는 태그부터 닫는 태그까지 모든 바이트가 확정된 hp:t 요소의 텍스트. [(시작 위치, 텍스트)]"""
    found = []
    for m in T_OPEN.finditer(out):
        if m.group(0).endswith(b"/>"):
            continue
        closing = b"</" + m.group(1) + b"t>"
        end = out.find(closing, m.end())
        if end < 0:
            continue
        end += len(closing)
        if known.find(b"\x00", m.start(), end) != -1:
            continue
        span = out[m.start():end]
        if T_OPEN.search(span, 1):
            continue                                   # 닫는 태그를 건너뛴 잘못된 짝
        decl = b"".join(b' xmlns:%s="urn:x:%s"' % (p, p) for p in sorted(set(PREFIX_RE.findall(span))))
        try:
            root = ElementTree.fromstring(b"<r" + decl + b">" + span + b"</r>")
        except ElementTree.ParseError:
            continue
        text = "".join(root[0].itertext())
        if text:
            found.append((m.start(), text))
    return found


def known_text_fragments(out: bytes, known: bytes, covered: list = (), min_chars: int = 4) -> list:
    """확정 바이트로만 이뤄진 문자 데이터 토막(요소 경계는 확인 못 한 미검증 조각). [(시작 위치, 텍스트)]

    covered : 이미 요소로 뽑은 구간 [(시작, 끝)] 은 제외한다.
    양쪽이 '>' 와 '<' 로 닫힌 토막은 문자 데이터로 본다. 한쪽이 미확정 바이트에 닿은 토막은
    한글이 2자 이상 있고 속성처럼 보이는 기호(= ")가 없을 때만 받아들인다.
    min_chars : 이보다 짧은 토막은 버린다. 0 이면 공백뿐인 토막도 돌려준다 (부록의 이은 글용).
    """
    fragments = []
    # min_chars 글자보다 짧은 확정 구간에서는 토막이 나올 수 없으므로 건너뛴다 (글자 하나는 1 B 이상)
    for run in re.finditer(rb"\x01{%d,}" % max(1, min_chars), known):
        a, b = run.start(), run.end()
        piece = out[a:b]
        lead = 0
        while lead < len(piece) and piece[lead] & 0xC0 == 0x80:
            lead += 1
        text = None
        for cut in range(4):
            try:
                text = piece[lead:len(piece) - cut].decode("utf-8")
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            continue
        offset = a + lead
        seen_chars = raw_len = 0                           # 토막 시작까지의 바이트 수를 앞에서부터 이어 센다
        for m in CHARDATA_RE.finditer(text):
            body = m.group(2)
            closed = m.group(1) == ">" and m.end() < len(text)
            raw_len += len(text[seen_chars:m.start(2)].encode("utf-8"))
            seen_chars = m.start(2)
            body = html.unescape(body)                     # &quot; 등으로 숨은 속성 기호도 걸러지도록 먼저 푼다
            if not closed and (len(HANGUL_RE.findall(body)) < 2 or "=" in body or '"' in body):
                continue
            if len(body.strip()) < min_chars:
                continue
            at = offset + raw_len
            if any(s <= at < e for s, e in covered):
                continue
            fragments.append((at, body))
    return fragments


# ------------------------------------------------------------ STORED 엔트리의 손상 지도
def stored_intact_ranges(entry: dict, ranges) -> list:
    """STORED 엔트리에서 손상 구간과 겹치지 않는 바이트 구간 [(시작, 끝)] (엔트리 데이터 기준).

    STORED 데이터는 압축이 없어 손상 구간 밖의 바이트가 원본 그대로다. 기존 복구기도 이 바이트를
    payload 에 담지만 어디가 온전한지는 알려 주지 않는다. 이 함수는 그 '지도'만 만든다.
    """
    start, size = entry["data_offset"], entry["compressed_size"]
    if entry["method"] != 0 or entry["has_descriptor"] or size <= 0:
        return []
    intact, cursor = [], 0
    for s, e in sorted(ranges):
        s, e = max(s - start, 0), min(e - start, size)
        if e <= 0 or s >= size:
            continue
        if s > cursor:
            intact.append((cursor, s))
        cursor = max(cursor, e)
    if cursor < size:
        intact.append((cursor, size))
    return intact


# ------------------------------------------------------------ 문서 단위 (공통)
def all_local_headers(data: bytes, end: int = None) -> list:
    """그럴듯한 로컬 헤더 전부(데이터 시작이 손상돼 기존 목록에서 빠진 엔트리 포함). 기존 탐색 함수를 쓴다."""
    if find_entries is not None:                       # 통합본: common/hwpx_core.find_entries
        found = find_entries(data, end=end)
    else:                                              # 이전 배치: recover_partial.parse_header
        found, pos = [], data.find(LOCAL_SIG)
        while pos != -1:
            header = parse_header(data, pos)
            if header is not None:
                found.append(header)
            pos = data.find(LOCAL_SIG, pos + 4)
    headers = {}
    for header in found:
        headers.setdefault(header["name"], header)
    return list(headers.values())


def resync_sections(data: bytes, headers: list, ranges, skip=(), fragments: bool = True,
                    keep_bytes: bool = False) -> dict:
    """손상된 section 엔트리들에 재동기화를 적용한다. 패밀리와 프로젝트 배치에 상관없이 같은 함수다.

    headers : 로컬 헤더 dict 목록 (name, data_offset, compressed_size, original_size, method, has_descriptor)
    ranges  : 손상 구간 [(시작, 끝)] (피해 파일 기준 바이트). 어느 패밀리든 이 형식으로 넘긴다.
    skip    : 이미 온전하게 복구돼 다시 볼 필요가 없는 엔트리 이름
    반환    : {"elements": {엔트리 이름: [텍스트]}, "fragments": {엔트리 이름: [텍스트]}, "report": [...]}
    """
    out = {"elements": {}, "fragments": {}, "report": []}
    sections = sorted((h for h in headers if SECTION_RE.match(h["name"]) and h["name"] not in skip),
                      key=lambda h: int(SECTION_RE.match(h["name"]).group(1)))
    for header in sections:
        name = header["name"]
        info = resync_entry(data, header, ranges)
        report = {"name": name, "holes": info["holes"], "segments": []}
        out["elements"][name], out["fragments"][name] = [], []
        for seg in info["segments"]:
            report["segments"].append({
                "kind": seg["kind"], "status": seg["status"], "confirmed": seg["confirmed"],
                "position": seg["position"], "start_bit": seg["start_bit"], "stop_bit": seg["stop_bit"],
                "output_bytes": len(seg["out"]), "known_bytes": seg["known"].count(1),
            })
            if keep_bytes:                             # 평가기가 바이트 단위 정확성을 확인할 때만 사용
                report["segments"][-1].update(out=seg["out"], known=seg["known"])
            if seg["kind"] == "prefix":
                continue                               # 앞부분 텍스트는 기존 방식이 이미 뽑았다
            elements = known_text_elements(seg["out"], seg["known"])
            out["elements"][name].extend(t for _, t in elements)
            if fragments:
                covered = []
                for m in T_OPEN.finditer(seg["out"]):
                    close = seg["out"].find(b"</" + m.group(1) + b"t>", m.end())
                    if close >= 0 and seg["known"].find(b"\x00", m.start(), close) == -1:
                        covered.append((m.start(), close))
                out["fragments"][name].extend(
                    t for _, t in known_text_fragments(seg["out"], seg["known"], covered))
        out["report"].append(report)
    return out


# ------------------------------------------------------------ 문서 단위: 통합본(모으기) 연결
def extract_resync(data: bytes, damage_ranges=None, fragments: bool = True, keep_bytes: bool = False) -> dict:
    """통합본의 extractor.extract 결과 + 손상 구간 뒤 재동기화 결과.

    damage_ranges : None 이면 판정 모듈(identify)이 정한 암호화 구간을 쓴다. 패밀리별 구간 계산은
                    기존 patterns / identify 가 하고, 이 함수는 받은 구간만 쓴다.
                    구간을 모르는 문서(판별 미상)는 재동기화를 하지 않고 기존 결과만 돌려준다.
    추가되는 키
        resync_elements   {section 이름: [손상 뒤에서 확정된 hp:t 요소 텍스트]}  (미검증 등급)
        resync_fragments  {section 이름: [요소 경계를 확인하지 못한 문자 데이터 조각]}
        resync_report     엔트리별 구간 정보
        damage_ranges_known
    기존 키(text, items, judged ...)는 extractor.extract 가 돌려준 그대로다.
    """
    from extractor import extract                      # 통합본에서만 존재 (m3_recovery/extractor.py)
    result = extract(data)
    result.update(resync_elements={}, resync_fragments={}, resync_report=[], damage_ranges_known=False)
    info = result["judged"]["footer"]
    ranges = damage_ranges if damage_ranges is not None else (info or {}).get("ranges")
    if not ranges:
        return result
    result["damage_ranges_known"] = True
    end = (info or {}).get("content_end")
    complete = {item["name"] for item in result["items"] if item["status"] == "complete"}
    extra = resync_sections(data, all_local_headers(data, end), ranges, skip=complete,
                            fragments=fragments, keep_bytes=keep_bytes)
    result.update(resync_elements=extra["elements"], resync_fragments=extra["fragments"],
                  resync_report=extra["report"])
    return result


# ------------------------------------------------------------ 문서 단위: HWPX-Recovery(이전) 연결
def damage_ranges_from_footer(data: bytes):
    """피해 문서 끝의 Medusa 푸터로 손상 구간을 계산한다. 푸터가 없으면 None."""
    footer = read_footer(data)
    if not footer or not 0 < footer[0] <= len(data) or footer[1] < 1:
        return None
    return encrypted_ranges(*footer)


def recover_bytes_resync(data: bytes, damage_ranges=None, fragments: bool = True,
                         keep_bytes: bool = False) -> dict:
    """recover_partial.recover_bytes 결과 + 손상 구간 뒤 재동기화 결과.

    damage_ranges : 손상 구간 [(시작, 끝)] (파일 기준 바이트). None 이면 Medusa 푸터로 계산.
                    구할 수 없으면 재동기화를 하지 않고 기존 결과만 돌려준다.
    추가되는 키
        texts_baseline   기존 방식의 본문 텍스트 (비교용, recover_bytes 의 texts 와 같음)
        texts            기존 텍스트 + 재동기화로 확정된 hp:t 요소 (section 순서, 스트림 순서)
        resync_texts     재동기화로 추가된 요소만
        resync_fragments 요소 경계를 확인하지 못한 문자 데이터 조각 (미검증, texts 에 넣지 않음)
        resync_report    엔트리별 구간 정보
        stored_maps      STORED 부분 손상 엔트리의 온전 구간 지도
    keep_bytes=True 이면 resync_report 의 각 구간에 out / known 바이트를 함께 담는다.
    """
    base = recover_bytes(data)
    result = dict(base, texts_baseline=base["texts"], resync_texts=[], resync_fragments=[],
                  resync_report=[], stored_maps={}, damage_ranges_known=False)
    ranges = damage_ranges if damage_ranges is not None else damage_ranges_from_footer(data)
    if not ranges:
        return result
    result["damage_ranges_known"] = True

    by_name = {e["name"]: e for e in base["entries"]}
    for name, entry in by_name.items():
        if entry["method"] == 0 and entry["status"] == "partial":
            result["stored_maps"][name] = stored_intact_ranges(entry, ranges)

    complete = {n for n, e in by_name.items() if e["status"] == "complete"}
    headers = {h["name"]: h for h in all_local_headers(data)}
    headers.update({n: e for n, e in by_name.items() if n in headers})     # 기존 목록의 항목을 우선
    extra = resync_sections(data, list(headers.values()), ranges, skip=complete,
                            fragments=fragments, keep_bytes=keep_bytes)
    texts = []
    for name in sorted((n for n in headers if SECTION_RE.match(n)), key=lambda n: int(SECTION_RE.match(n).group(1))):
        entry = by_name.get(name)
        if entry is not None:
            texts.extend(text_elements(entry["payload"], entry["status"] == "complete"))
        texts.extend(extra["elements"].get(name, []))
        result["resync_texts"].extend(extra["elements"].get(name, []))
        result["resync_fragments"].extend(extra["fragments"].get(name, []))
    result["resync_report"] = extra["report"]
    result["texts"] = texts
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="손상 구간 뒤 DEFLATE 재동기화 부분 복구")
    parser.add_argument("damaged", help="피해 문서 경로")
    args = parser.parse_args()
    path = Path(args.damaged)
    if not path.is_file():
        print(f"[오류] 파일을 찾을 수 없음: {path}")
        return 1
    data = path.read_bytes()
    if recover_bytes is None:                          # 통합본 배치: extractor + identify 를 쓴다
        result = extract_resync(data)
        result["texts_baseline"] = result["text"]
        result["resync_texts"] = [t for texts in result["resync_elements"].values() for t in texts]
        result["resync_fragments"] = [t for texts in result["resync_fragments"].values() for t in texts]
        result["stored_maps"] = {}
        unit = "문단"
    else:
        result = recover_bytes_resync(data)
        unit = "요소"
    print(f"대상: {path}")
    if not result["damage_ranges_known"]:
        print("손상 구간을 알 수 없어 재동기화를 하지 않았습니다. 기존 결과와 같습니다.")
    base_chars = sum(len(t) for t in result["texts_baseline"])
    add_chars = sum(len(t) for t in result["resync_texts"])
    print(f"본문 텍스트(기존 방식): {unit} {len(result['texts_baseline'])}개, {base_chars}자")
    print(f"재동기화로 추가(미검증): 요소 {len(result['resync_texts'])}개, {add_chars}자")
    print(f"문자 데이터 조각(미검증, 요소 경계 미확인): {len(result['resync_fragments'])}개, "
          f"{sum(len(t) for t in result['resync_fragments'])}자")
    for report in result["resync_report"]:
        print(f"  {report['name']}: 손상 구간 {len(report['holes'])}개")
        for seg in report["segments"]:
            print(f"    [{seg['kind']:<7}] {seg['status']:<9} 출력 {seg['output_bytes']:>9} B, "
                  f"확정 {seg['known_bytes']:>9} B, 절대 위치 {seg['position']}, 구조 확인 {seg['confirmed']}")
    for name, ranges in result["stored_maps"].items():
        print(f"  STORED {name}: 온전 구간 {len(ranges)}개, {sum(e - s for s, e in ranges)} B")
    return 0


if __name__ == "__main__":
    sys.exit(main())
