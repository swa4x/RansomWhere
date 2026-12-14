"""
fragment_picker.py — 조각에서 본문 글자 고르기 (M3)

조각(deflate 를 중간부터 풀어 얻은 바이트)은 본문 글자, 태그 부스러기, 값을 모르는 자리(구멍, 0xFF)가 섞여 있다.
여기서는 그중 '본문 글자로 볼 수 있는 부분'만 고른다. 원본·라벨·키는 보지 않는다.
구멍은 채우지 않는다. 고른 글자는 모두 조각에 실제로 값이 나온 바이트다.

방법
    1. 토막 내기   구멍을 기준으로 값이 나온 토막으로 자른다. 토막 양 끝의 반쯤 잘린 글자(UTF-8)는 버린다.
    2. 토막 안에서 태그 가르기
         '<' 부터 '>' 까지는 태그다. 토막이 태그 중간에서 시작하면 첫 '>' 까지가 태그다.
         '>' 뒤와 '<' 앞은 글자 자리다 (XML 에서 태그 밖에 있는 것은 글자뿐이다)  → '확실'
         단, 옆에 보이는 태그가 본문 태그(<hp:t>)가 아닌 것이 분명하면 버린다.
         예: <hp:stringParam name="Command">http…  (설정값),  …입니다.</hp:shapeComment>  (도형 설명)
             앞 태그가 't>' 로 끝나거나 '/>' 로 끝나거나 닫는 태그면 본문으로 본다. 이름이 안 보이면 본문으로 본다.
    3. '<' 도 '>' 도 없는 토막은 내용으로 가린다
         ="  가 있으면 태그(속성)                                → 버림
         한글처럼 ASCII 가 아닌 글자가 있으면 본문               → '글자 있음'
         숫자·영문만 있으면 알 수 없다                           → '모름'
    4. '모름' 토막은 앞뒤가 모두 고른 글자이고 그 사이 구멍이 작을 때만 살린다 (JOIN_ASCII 바이트 이하)
       또, 작은 구멍(NEAR_TAG 바이트 이하) 바로 뒤에 'shapeComment>' 처럼 본문 태그가 아닌 닫는 이름이 이어지거나
       바로 앞이 '<hp:shapeCom' 처럼 본문 태그가 아닌 여는 태그로 끝나면 그 글자는 버린다.
       버리는 글자와 작은 구멍만 사이에 두고 이어진 글자도 같은 요소 안의 글자이므로 함께 버린다.
    5. 줄 만들기   고른 부분 사이가 작은 구멍뿐이면(JOIN_HOLE 바이트 이하) 한 줄로 잇고 구멍 자리에 □ 를 넣는다.
                   그 밖에는 줄을 바꾼다.

반환하는 것은 '고른 부분' 목록이다. 각 부분은 dict
    pos     조각 안에서의 시작 위치 (바이트)
    data    고른 바이트 (UTF-8 로 온전히 읽힌다)
    why     "확실"(태그 옆) / "글자 있음" / "사이"(모름 토막을 살린 것)
    gap     앞 부분과의 사이에 있는 구멍 바이트 수. 앞 부분과 같은 줄이 아니면 None
"""
import re

UNKNOWN = 0xFF
JOIN_HOLE = 12       # 고른 부분 사이의 구멍이 이 바이트 이하이면 한 줄로 잇는다 (한글 한 글자 = 3바이트)
JOIN_ASCII = 6       # '모름' 토막을 살릴 때 양옆 구멍의 최대 크기
NEAR_TAG = 8         # 글자와 옆 토막의 태그 이름 사이 구멍이 이 바이트 이하일 때만 그 이름을 보고 판단한다
HOLE_MARK = "□"
ENTITIES = {"&amp;": "&", "&lt;": "<", "&gt;": ">", "&quot;": '"', "&apos;": "'"}
TAG = re.compile(rb"<[^<>]*>?")


def known_parts(piece):
    """조각 → 값이 나온 토막 목록 [(위치, 바이트)]. 양 끝의 반쯤 잘린 글자는 뺀다."""
    parts, cursor = [], 0
    for chunk in piece.split(bytes([UNKNOWN])):
        if chunk:
            start, end = 0, len(chunk)
            while start < end and 0x80 <= chunk[start] < 0xC0:       # 앞: 글자의 뒷부분만 남은 것
                start += 1
            back = end                                               # 뒤: 글자의 앞부분만 남은 것
            while back > start and 0x80 <= chunk[back - 1] < 0xC0:
                back -= 1
            if back > start and chunk[back - 1] >= 0xC0:
                lead = chunk[back - 1]
                need = 2 if lead < 0xE0 else 3 if lead < 0xF0 else 4
                if end - (back - 1) < need:
                    end = back - 1
            elif back == start and end > start and chunk[start] >= 0x80:
                end = start
            if end > start:
                try:
                    chunk[start:end].decode("utf-8")
                except UnicodeDecodeError:
                    cursor += len(chunk) + 1
                    continue                                         # 글자로 읽히지 않는 토막은 버린다
                parts.append((cursor + start, chunk[start:end]))
        cursor += len(chunk) + 1
    return parts


def opens_text(tag):
    """글자 바로 앞에 보이는 태그(바이트, 앞이 잘렸을 수 있음) 뒤가 본문 글자 자리일 수 있는가"""
    if not tag.endswith(b">"):
        return False
    if tag.endswith(b"/>") or tag.startswith(b"</"):
        return True                                   # <hp:t> 안의 탭·줄바꿈 같은 요소 뒤, 또는 닫는 태그 뒤
    name = tag[:-1].lstrip(b"<")
    if not name:
        return True                                   # 이름이 구멍에 들어가 안 보인다
    return name in (b"t", b":t", b"p:t", b"hp:t")


def closes_text(tag):
    """글자 바로 뒤에 보이는 태그(바이트, 뒤가 잘렸을 수 있음) 앞이 본문 글자 자리일 수 있는가"""
    if not tag.startswith(b"</"):
        return True                                   # 여는 태그: <hp:t> 안의 탭·줄바꿈 같은 요소
    name = tag[2:].rstrip(b">")
    if tag.endswith(b">"):
        return name == b"hp:t"
    return b"hp:t".startswith(name)                   # 잘린 이름: 'hp:t' 의 앞부분이면 본문일 수 있다


def split_part(pos, chunk):
    """토막 하나 → [(위치, 바이트, 종류)]. 종류: "확실" / "글자 있음" / "모름" / "버림(앞)" / "버림(뒤)". 태그는 빠진다."""
    if b"<" not in chunk and b">" not in chunk:
        if b'="' in chunk or not chunk.strip():
            return []
        kind = "글자 있음" if any(b >= 0x80 for b in chunk) else "모름"
        return [(pos, chunk, kind)]
    pieces, cursor, before = [], 0, None              # pieces: (시작, 끝, 앞 태그, 뒤 태그)
    first_close, first_open = chunk.find(b">"), chunk.find(b"<")
    if first_close != -1 and (first_open == -1 or first_close < first_open):
        cursor = first_close + 1                                     # 태그 중간에서 시작한 토막
        before = chunk[:cursor]
    for match in TAG.finditer(chunk, cursor):
        if match.start() > cursor:
            pieces.append((cursor, match.start(), before, match.group()))
        cursor, before = match.end(), match.group()
    if cursor < len(chunk):
        pieces.append((cursor, len(chunk), before, None))
    out = []
    for start, end, before, after in pieces:
        text = chunk[start:end]
        if not text.strip():
            continue
        kind = "확실"
        if before is not None and not opens_text(before):
            kind = "버림(앞)"                          # 본문 태그가 아닌 태그 바로 뒤의 글자
        elif after is not None and not closes_text(after):
            kind = "버림(뒤)"                          # 본문 태그가 아닌 닫는 태그 바로 앞의 글자
        out.append((pos + start, text, kind))
    return out


NAME_THEN_CLOSE = re.compile(rb"^[A-Za-z:]*[A-Za-z]>")
OPEN_AT_END = re.compile(rb"<[A-Za-z:]+$")


def beside_other_tag(parts, index, pos, size):
    """글자 [pos, pos+size) 의 바로 옆 토막(parts[index] 의 앞뒤)에 본문 태그가 아닌 이름이 보이는가 → "앞" / "뒤" / None"""
    part_pos, chunk = parts[index]
    if pos + size == part_pos + len(chunk) and index + 1 < len(parts):          # 글자가 토막의 끝까지 → 다음 토막을 본다
        next_pos, next_chunk = parts[index + 1]
        match = NAME_THEN_CLOSE.match(next_chunk)
        if match and next_pos - pos - size <= NEAR_TAG and not b"</hp:t>".endswith(match.group()):
            return "뒤"
    if pos == part_pos and index > 0:                                           # 글자가 토막의 처음부터 → 앞 토막을 본다
        prev_pos, prev_chunk = parts[index - 1]
        match = OPEN_AT_END.search(prev_chunk)
        if match and pos - prev_pos - len(prev_chunk) <= NEAR_TAG and not b"<hp:t".startswith(match.group()):
            return "앞"
    return None


def pick(piece, join_hole=None, join_ascii=None):
    """조각 바이트 → 고른 부분 목록 (위 설명 참고)"""
    join_hole = JOIN_HOLE if join_hole is None else join_hole
    join_ascii = JOIN_ASCII if join_ascii is None else join_ascii
    candidates = []
    parts = known_parts(piece)
    for index, (pos, chunk) in enumerate(parts):
        for p, c, kind in split_part(pos, chunk):
            side = beside_other_tag(parts, index, p, len(c)) if not kind.startswith("버림") else None
            candidates.append((p, c, f"버림({side})" if side else kind))

    def only_holes(a, b):
        """조각의 [a, b) 가 전부 구멍인가"""
        return b >= a and piece.count(UNKNOWN, a, b) == b - a

    def joined(i):
        """candidates[i] 와 candidates[i + 1] 이 작은 구멍만 사이에 두고 이어지는가 (같은 글자 묶음으로 본다)"""
        left = candidates[i][0] + len(candidates[i][1])
        right = candidates[i + 1][0]
        return right - left <= join_hole and only_holes(left, right)

    # 버리는 글자와 이어진 글자도 같은 요소 안의 글자이므로 함께 버린다 ('사□각□니다.' + shapeComment → 전부)
    drop = [kind.startswith("버림") for _, _, kind in candidates]
    for i in range(len(candidates) - 2, -1, -1):
        if candidates[i + 1][2] == "버림(뒤)" and joined(i) and candidates[i][2] in ("글자 있음", "모름", "버림(뒤)"):
            candidates[i] = (candidates[i][0], candidates[i][1], "버림(뒤)")
            drop[i] = True
    for i in range(1, len(candidates)):
        if candidates[i - 1][2] == "버림(앞)" and joined(i - 1) and candidates[i][2] in ("글자 있음", "모름", "버림(앞)"):
            candidates[i] = (candidates[i][0], candidates[i][1], "버림(앞)")
            drop[i] = True
    candidates = [c for c, dropped in zip(candidates, drop) if not dropped]

    keep = [kind != "모름" for _, _, kind in candidates]
    for i, (pos, chunk, kind) in enumerate(candidates):
        if kind != "모름" or i == 0 or i == len(candidates) - 1:
            continue
        before, after = candidates[i - 1], candidates[i + 1]
        left, right = before[0] + len(before[1]), after[0]
        if (keep[i - 1] and after[2] != "모름" and pos - left <= join_ascii and right - pos - len(chunk) <= join_ascii
                and only_holes(left, pos) and only_holes(pos + len(chunk), right)):
            keep[i] = True
    picked, last_end = [], None
    for (pos, chunk, kind), wanted in zip(candidates, keep):
        if not wanted:
            continue
        gap = None
        if last_end is not None and pos - last_end <= join_hole and only_holes(last_end, pos):
            gap = pos - last_end
        picked.append({"pos": pos, "data": chunk, "why": "사이" if kind == "모름" else kind, "gap": gap})
        last_end = pos + len(chunk)
    return picked


def unescape(text):
    return re.sub(r"&(amp|lt|gt|quot|apos);", lambda m: ENTITIES[m.group(0)], text)


def lines_of(picked):
    """고른 부분 목록 → 줄 목록 (보여 줄 글). 이어 붙인 자리의 구멍은 □ 하나로 적는다."""
    lines, line = [], []
    for part in picked:
        text = unescape(part["data"].decode("utf-8"))
        if part["gap"] is None:
            if line:
                lines.append("".join(line))
            line = [text]
        else:
            line.append((HOLE_MARK if part["gap"] else "") + text)
    if line:
        lines.append("".join(line))
    return [l for l in lines if l.strip()]
