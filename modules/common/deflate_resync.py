"""
deflate_resync.py — 압축 스트림을 '중간부터' 풀기 (deflate 재동기화)

deflate 는 원래 처음부터 풀어야 한다. 그래서 엔트리 앞쪽이 암호화되면 뒤에 평문으로 남은 압축 데이터도 못 쓴다.
이 모듈은 암호화 구간 뒤의 평문 압축 데이터에서 다시 풀기 시작할 수 있는 지점을 찾아 거기서부터 푼다.

원리
    1) deflate 스트림은 여러 '블록'으로 나뉘고, 각 블록은 자기 머리(허프만 표)를 따로 갖는다.
       그래서 블록이 시작하는 지점을 찾으면 앞 데이터 없이도 거기서부터 풀 수 있다.
    2) 블록은 바이트 경계가 아니라 '비트' 위치에서 시작한다. 그래서 모든 바이트 x 8 비트 위치를 하나씩 시도한다.
       시도 = 그 위치부터 풀어 보고, 나온 것이 글자(UTF-8 텍스트)처럼 보이는지 확인.
    3) deflate 는 "앞에서 나온 글자 N개를 다시 복사" 명령을 쓴다. 중간부터 풀면 그 '앞'이 없다.
       없는 부분에서 복사해 온 바이트는 값을 알 수 없다. 이 모듈은 그런 바이트를 UNKNOWN(0xFF)으로 표시한다.
       (0xFF 는 UTF-8 텍스트에 나올 수 없는 값이라 표시로 쓸 수 있다. 그래서 이 방법은 텍스트 엔트리 전용이다.)

결과로 나오는 것은 '구멍이 있는 조각'이다. 태그처럼 반복되는 부분은 구멍이 되기 쉽고,
본문 글자처럼 처음 나오는 부분은 값이 그대로 나온다.

두 가지 방법이 있다.

    resync(compressed, at_stream_end)
        평문 구간 안에서 '새 블록이 시작하는 지점'을 찾아 거기서부터 푼다. 엔트리의 앞부분이 없어도 된다.
        한글 문서의 section 은 대부분 블록이 하나뿐이라 이런 지점이 드물다.

    continue_block(prefix, run, at_stream_end)
        엔트리의 앞부분(prefix)이 평문으로 남아 있을 때 쓴다. 블록 머리의 허프만 표는 앞부분에 있으므로,
        그 표를 그대로 써서 암호화 구간 뒤의 평문(run)을 블록 '중간'부터 이어 푼다.

    둘 다 조각 하나(start_bit, data, finished) 또는 None 을 돌려준다.
"""
import zlib

UNKNOWN = 0xFF
WINDOW = bytes([UNKNOWN]) * 32768        # '앞 데이터' 자리에 넣어 두는 표시. 여기서 복사해 온 바이트는 0xFF 가 된다
PROBE = 256                              # 한 위치를 시험할 때 먼저 풀어 보는 압축 바이트 수
MIN_KNOWN = 48                           # 값이 나온 바이트가 이만큼은 있어야 한다
MIN_DISTINCT = 10                        # 그 바이트들의 종류가 이만큼은 돼야 한다 (같은 글자만 반복되면 우연일 수 있다)
MIN_RUN = 64                             # 이보다 짧은 평문 구간은 시도하지 않는다 (우연히 통과할 수 있다)
BAD_BYTES = bytes(b for b in range(256) if (b < 0x20 and b not in (9, 10, 13)) or b in (0x7F, 0xC0, 0xC1) or 0xF5 <= b < 0xFF)
STRIP_UNKNOWN = bytes([UNKNOWN])


def shift_bits(data, bits):
    """바이트열을 비트 단위로 당긴다 (deflate 는 바이트 안에서 낮은 비트부터 쓴다)"""
    return (int.from_bytes(data, "little") >> bits).to_bytes(len(data), "little") if bits else data


def looks_like_text(out, min_known=MIN_KNOWN, min_distinct=MIN_DISTINCT):
    """UNKNOWN 을 뺀 나머지가 UTF-8 텍스트로 보이는가"""
    known = out.replace(STRIP_UNKNOWN, b"")
    if len(known) < min_known or len(set(known)) < min_distinct:
        return False
    if known.translate(None, BAD_BYTES) != known:            # 제어 문자나 UTF-8 에 없는 바이트가 있음
        return False
    if sum(known.count(bytes([b])) for b in (9, 10, 13)) * 5 > len(known):
        return False
    for piece in out.split(STRIP_UNKNOWN):                   # 구멍 사이의 조각마다 UTF-8 인지 확인
        if not piece:
            continue
        piece = piece.lstrip(bytes(range(0x80, 0xC0)))[:None]   # 글자 중간에서 시작한 경우 앞의 이어지는 바이트는 봐준다
        try:
            piece.decode("utf-8")
        except UnicodeDecodeError as error:
            if error.end < len(piece) or len(piece) - error.start > 3:   # 끝에서 잘린 글자만 봐준다
                return False
    return True


def inflate_all(data):
    """data 의 첫 비트부터 끝까지 푼다. 반환: (나온 바이트, 스트림이 정상 종료했는가, 쓴 입력 바이트 수, 오류 없이 풀렸는가)"""
    engine = zlib.decompressobj(-15, zdict=WINDOW)
    out = bytearray()
    pos = 0
    while pos < len(data) and not engine.eof:
        chunk = data[pos:pos + 1024]
        try:
            out += engine.decompress(chunk)
        except zlib.error:
            return bytes(out), False, pos, False
        pos += len(chunk) - len(engine.unused_data)
    return bytes(out), engine.eof, pos, True


def resync(compressed, at_stream_end, scan_limit=None):
    """평문 압축 데이터에서 다시 풀 수 있는 지점을 찾아 거기서부터 끝까지 푼다. 못 찾으면 None.

    compressed      암호화 구간 뒤에 평문으로 남은 압축 바이트 (스트림의 중간부터)
    at_stream_end   compressed 의 끝이 이 압축 스트림(엔트리)의 끝인가.
                    True  → 스트림이 정확히 여기서 끝나야 인정한다
                    False → 끝(다음 암호화 구간 앞)까지 오류 없이 풀리고, 스트림이 그 전에 끝나지 않아야 인정한다
    scan_limit      시작 지점을 찾을 때 훑는 바이트 수의 상한 (None 이면 끝까지)

    인정 조건이 엄격한 이유: 블록 시작이 아닌 곳에서 풀기 시작해도 한동안은 '풀리는 것처럼' 보일 수 있다.
    진짜 시작 지점이라면 남은 평문 전체가 오류 없이 풀리고, 나온 것이 텍스트여야 한다.

    반환: dict
        start_bit   compressed 안에서 풀기 시작한 비트 위치
        data        풀린 바이트. 값을 모르는 자리는 0xFF
        finished    스트림의 끝까지 풀었는가
    """
    if len(compressed) < MIN_RUN:
        return None
    tail = 0 if at_stream_end else 2             # 끝의 2바이트는 비트를 당기면서 온전하지 않을 수 있어 쓰지 않는다
    shifted = [shift_bits(compressed, bits) for bits in range(8)]
    last = len(compressed) - tail - 8
    if scan_limit is not None:
        last = min(last, scan_limit)
    for position in range(max(0, last)):
        for bits in range(8):
            source = shifted[bits]
            engine = zlib.decompressobj(-15, zdict=WINDOW)
            try:
                probe = engine.decompress(source[position:min(position + PROBE, len(source) - tail)])
            except zlib.error:
                continue
            if not looks_like_text(probe, min_known=8, min_distinct=4):     # 1차: 싸게 걸러 낸다
                continue
            body = source[position:len(source) - tail]
            out, finished, used, clean = inflate_all(body)
            if not clean or finished != at_stream_end:
                continue
            if at_stream_end and len(body) - used > 1:
                continue
            if not at_stream_end and used != len(body):
                continue
            if looks_like_text(out):                                        # 2차: 전체 결과로 확인
                return {"start_bit": position * 8 + bits, "data": out, "finished": finished}
    return None


# ---------------------------------------------------------------- 블록 머리(허프만 표) 읽기
# zlib 은 "블록의 어디까지가 머리인지", "기호가 어느 비트에서 시작하는지"를 알려 주지 않는다.
# 그래서 그 두 가지만 순수 파이썬으로 직접 읽는다. 실제로 푸는 일은 계속 zlib 이 한다.
LENGTH_BASE = (3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31, 35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258)
LENGTH_EXTRA = (0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0)
DIST_EXTRA = (0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12, 13, 13)
CODE_ORDER = (16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15)
CANDIDATES = 64              # 기호 하나(길이 + 거리 + 덧붙는 비트)는 최대 48비트다. 연속 64비트 안에는 기호 시작이 반드시 있다
SYNC_LIMIT = 200000          # 시작 위치를 맞추느라 읽어 보는 비트 수의 상한


class _Broken(Exception):
    """deflate 형식에 맞지 않는 비트를 만남"""


def _peek(data, pos, count):
    return (int.from_bytes(data[pos >> 3:(pos >> 3) + 5], "little") >> (pos & 7)) & ((1 << count) - 1)


def _table(lengths):
    """코드 길이 목록 → (최대 길이, 표). 표[비트] = (기호, 길이)"""
    longest = max(lengths) if lengths else 0
    if not longest:
        return 0, [None]
    count = [0] * (longest + 1)
    for length in lengths:
        count[length] += 1
    count[0] = 0
    code, first = 0, [0] * (longest + 2)
    for bits in range(1, longest + 1):
        code = (code + count[bits - 1]) << 1
        first[bits] = code
    table = [None] * (1 << longest)
    for symbol, length in enumerate(lengths):
        if not length:
            continue
        value = first[length]
        first[length] += 1
        if value >> length:
            raise _Broken("코드 길이가 맞지 않음")
        reverse = int(format(value, f"0{length}b")[::-1], 2)          # deflate 는 코드를 뒤집어서 쓴다
        for index in range(reverse, 1 << longest, 1 << length):
            table[index] = (symbol, length)
    return longest, table


_FIXED = None


def _header(data, pos):
    """pos 비트에서 시작하는 블록의 머리를 읽는다.
    반환: (마지막 블록인가, 종류, 머리가 끝나는 비트, 글자·길이 표, 거리 표). 무압축 블록은 표 자리에 (길이, None)"""
    global _FIXED
    final, kind = _peek(data, pos, 1), _peek(data, pos, 3) >> 1
    pos += 3
    if kind == 0:
        pos = (pos + 7) & ~7
        size = _peek(data, pos, 16)
        if size ^ _peek(data, pos + 16, 16) != 0xFFFF:
            raise _Broken("무압축 블록의 길이 확인 값이 맞지 않음")
        return final, 0, pos + 32, size, None
    if kind == 1:
        if _FIXED is None:
            _FIXED = (_table([8] * 144 + [9] * 112 + [7] * 24 + [8] * 8), _table([5] * 30))
        return final, 1, pos, _FIXED[0], _FIXED[1]
    if kind == 3:
        raise _Broken("없는 블록 종류")
    hlit, hdist, hclen = _peek(data, pos, 5) + 257, (_peek(data, pos, 10) >> 5) + 1, (_peek(data, pos, 14) >> 10) + 4
    pos += 14
    if hlit > 286 or hdist > 30:
        raise _Broken("표 크기가 맞지 않음")
    order = [0] * 19
    for index in range(hclen):
        order[CODE_ORDER[index]] = _peek(data, pos, 3)
        pos += 3
    code_bits, code_table = _table(order)
    lengths = []
    while len(lengths) < hlit + hdist:
        entry = code_table[_peek(data, pos, code_bits)]
        if entry is None:
            raise _Broken("표를 읽을 수 없음")
        symbol, used = entry
        pos += used
        if symbol < 16:
            lengths.append(symbol)
        elif symbol == 16:
            if not lengths:
                raise _Broken("표를 읽을 수 없음")
            lengths += [lengths[-1]] * (3 + _peek(data, pos, 2))
            pos += 2
        elif symbol == 17:
            lengths += [0] * (3 + _peek(data, pos, 3))
            pos += 3
        else:
            lengths += [0] * (11 + _peek(data, pos, 7))
            pos += 7
    if len(lengths) != hlit + hdist:
        raise _Broken("표 길이가 맞지 않음")
    return final, 2, pos, _table(lengths[:hlit]), _table(lengths[hlit:])


def _symbol(data, pos, lit, dist):
    """기호 하나를 읽는다. 반환: (다음 비트 위치, 나오는 바이트 수). 블록 끝 기호면 바이트 수가 -1"""
    entry = lit[1][_peek(data, pos, lit[0])]
    if entry is None:
        raise _Broken("없는 기호")
    symbol, used = entry
    pos += used
    if symbol < 256:
        return pos, 1
    if symbol == 256:
        return pos, -1
    if symbol > 285:
        raise _Broken("없는 길이 기호")
    extra = LENGTH_EXTRA[symbol - 257]
    size = LENGTH_BASE[symbol - 257] + _peek(data, pos, extra)
    pos += extra
    entry = dist[1][_peek(data, pos, dist[0])] if dist[0] else None
    if entry is None or entry[0] > 29:
        raise _Broken("없는 거리 기호")
    return pos + entry[1] + DIST_EXTRA[entry[0]], size


def walk_blocks(compressed, positions=None):
    """raw deflate 데이터를 처음부터 따라가며 블록을 적는다. 데이터가 중간에서 끝나도 된다 (거기까지만 적는다).
    positions 에 dict 를 주면 '블록·기호가 시작하는 비트 위치 → 그때까지 나온 바이트 수'를 채운다 (점검용).
    반환: 블록 목록. 각 블록은 dict: start(시작 비트), kind(0 무압축, 1 고정, 2 동적), header_end(머리가 끝나는 비트),
          final, produced(이 블록 전까지 나온 바이트 수), lit, dist(표), complete(블록 끝까지 데이터 안에 있는가)"""
    data = compressed + bytes(8)
    limit = len(compressed) * 8
    pos, produced, blocks = 0, 0, []
    try:
        while pos < limit:
            final, kind, header_end, lit, dist = _header(data, pos)
            if header_end > limit:
                break                                        # 머리가 데이터 밖으로 넘어감
            block = {"start": pos, "kind": kind, "header_end": header_end, "final": final, "produced": produced,
                     "lit": lit, "dist": dist, "complete": False}
            blocks.append(block)
            if positions is not None:
                positions[pos] = produced
            pos = header_end
            if kind == 0:
                pos += lit * 8
                produced += lit
                if pos > limit:
                    break
            else:
                while True:
                    if positions is not None:
                        positions[pos] = produced
                    after, size = _symbol(data, pos, lit, dist)
                    if after > limit:
                        return blocks
                    pos = after
                    if size < 0:
                        break
                    produced += size
            block["complete"] = True
            if final:
                break
    except _Broken:
        pass
    return blocks


def block_starts(compressed):
    """점검용: 온전한 스트림의 블록 목록 [(시작 비트 위치, 종류, 그때까지 나온 바이트 수)]"""
    return [(b["start"], b["kind"], b["produced"]) for b in walk_blocks(compressed)]


# ---------------------------------------------------------------- 표를 가진 채 블록 중간에서 이어 풀기
def looks_like_xml(out):
    """값이 나온 부분에 XML 에서 있을 수 없는 모양이 없는가 (틀린 표로 풀면 태그 글자가 아무렇게나 섞여 나온다)"""
    for piece in out.split(STRIP_UNKNOWN):
        for index in range(len(piece) - 1):
            if piece[index] == 0x3C:                         # '<' 다음은 이름, '/', '?', '!' 만 올 수 있다
                following = piece[index + 1]
                if not (following in b"/?!_:" or 65 <= following <= 90 or 97 <= following <= 122):
                    return False
            elif piece[index] == 0x26 and len(piece) - index > 10:   # '&' 다음은 &이름; 꼴이어야 한다
                name = piece[index + 1:index + 10]
                if b";" not in name or not (name[:1].isalpha() or name[:1] == b"#"):
                    return False
    return True


def active_block(prefix):
    """엔트리의 평문 앞부분(prefix) 끝에서 진행 중이던 블록이 '마지막 블록'이면 그 블록을 돌려준다. 아니면 None.

    마지막 블록 표시(BFINAL)가 붙은 블록이어야 하는 이유: 그 뒤로는 새 블록이 없다는 뜻이므로,
    스트림의 나머지 전부가 이 블록의 표로 압축돼 있다는 것이 보장된다.
    마지막 블록이 아니면 암호화 구간 안에서 블록이 바뀌었을 수 있고, 그때 옛 표로 풀면 그럴듯하지만 틀린 글자가 나온다
    (같은 문서의 블록끼리는 표가 비슷하다). 그 위험을 피하려고 보장되는 경우에만 쓴다."""
    blocks = walk_blocks(prefix)
    if not blocks or blocks[-1]["complete"] or blocks[-1]["kind"] == 0 or not blocks[-1]["final"]:
        return None
    return blocks[-1]


def sync_point(run, block):
    """run(암호화 구간 뒤의 평문 압축 바이트) 안에서 기호가 시작하는 비트 위치 하나를 찾는다. 못 찾으면 None.

    암호화 구간이 끝난 바로 뒤가 기호의 시작이라는 보장은 없다. 그래서 연속된 비트 위치 CANDIDATES 개에서
    각각 읽기 시작한다. 허프만 부호는 틀린 위치에서 읽기 시작해도 몇 기호 뒤에는 올바른 경계로 맞춰지므로,
    모든 후보가 같은 비트 위치에 도달할 때까지 가장 뒤처진 후보를 한 기호씩 전진시킨다.
    후보 가운데 하나는 진짜 기호 시작이고 그 후보는 진짜 경계만 밟으므로, 모두가 만난 곳은 진짜 경계다."""
    data = run + bytes(8)
    limit = min(len(run) * 8, SYNC_LIMIT)
    positions = list(range(min(CANDIDATES, limit)))
    lit, dist = block["lit"], block["dist"]
    while positions:
        lowest, highest = min(positions), max(positions)
        if lowest == highest:
            return lowest
        if highest >= limit:
            return None
        moved = []
        for pos in positions:
            if pos != lowest:
                moved.append(pos)
                continue
            try:
                after, size = _symbol(data, pos, lit, dist)
            except _Broken:
                continue                                     # 이 후보는 진짜 시작이 아니다. 버린다
            if size < 0:
                return None                                  # 블록이 끝남. 표가 바뀌므로 이 방법으로는 못 잇는다
            moved.append(after)
        positions = list(set(moved))
    return None


def continue_block(prefix, run, at_stream_end):
    """엔트리 앞부분에서 읽은 표로, 암호화 구간 뒤의 평문(run)을 블록 중간부터 이어 푼다. 안 되면 None.

    prefix          엔트리의 압축 데이터 중 첫 암호화 바이트 앞까지 (여기에 블록 머리 = 허프만 표가 있다)
    run             암호화 구간 뒤에 평문으로 남은 압축 바이트
    at_stream_end   run 의 끝이 이 압축 스트림(엔트리)의 끝인가

    조건: 앞부분 끝에서 진행 중이던 블록이 스트림의 마지막 블록이어야 한다 (active_block 참고).
          한글 문서의 section 은 대부분 블록이 하나뿐이라 이 조건을 만족한다.
          그 밖에 결과가 텍스트이고 XML 로서 말이 되는지도 확인한다. 통과하지 못하면 None.

    반환: dict  start_bit(run 안에서 풀기 시작한 비트), data(풀린 바이트, 모르는 자리는 0xFF), finished
    """
    if len(run) < MIN_RUN:
        return None
    block = active_block(prefix)
    if block is None:
        return None
    start = sync_point(run, block)
    if start is None:
        return None
    head_bits = block["header_end"] - block["start"]
    head = (int.from_bytes(prefix, "little") >> block["start"]) & ((1 << head_bits) - 1)
    body_bits = len(run) * 8 - start
    if not at_stream_end:
        body_bits -= (head_bits + body_bits) % 8             # 바이트 경계에서 끝나게 끝의 비트를 몇 개 버린다
    if body_bits <= 0:
        return None
    body = (int.from_bytes(run, "little") >> start) & ((1 << body_bits) - 1)
    stream = (head | (body << head_bits)).to_bytes((head_bits + body_bits + 7) // 8, "little")
    out, finished, used, clean = inflate_all(stream)         # 머리 + 중간부터의 데이터를 이어 붙여 zlib 으로 푼다
    if not clean or finished != at_stream_end:
        return None
    if at_stream_end and len(stream) - used > 1:
        return None
    if not at_stream_end and used != len(stream):
        return None
    if not looks_like_text(out) or not looks_like_xml(out):
        return None
    return {"start_bit": start, "data": out, "finished": finished}
