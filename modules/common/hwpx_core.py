"""
hwpx_core.py — 공통 코어 (m2 ~ m4 가 import 해서 쓴다)

    interval_for        파일 크기 → 간격 I
    encrypted_ranges    암호화된 바이트 구간 목록
    find_entries        로컬 헤더(PK\\x03\\x04)를 찾아 엔트리 목록 만들기 (카빙)
    inflate_prefix      압축 데이터를 풀 수 있는 데까지 풀기 (부분 해제)

혼자 실행하면 파일 하나의 엔트리 목록을 보여 준다:
    python modules/common/hwpx_core.py <파일>
"""
import math
import struct
import sys
import zlib
from pathlib import Path

BLOCK = 4096
LOCAL_SIG = b"PK\x03\x04"                        # 로컬 파일 헤더 시그니처
LOCAL_HEADER = struct.Struct("<4sHHHHHIIIHH")    # 고정 부분 30바이트


# ---------------------------------------------------------------- 1. 간격표 · 암호화 구간
def interval_for(size):
    """파일 크기 → 간격 I (Medusa 논문 Table 2)"""
    if size < 8 * 1024:
        return 1
    if size < 1024 * 1024:
        return 4
    if size < 20 * 1024 * 1024:
        return 512
    return max(1, size // 1228800)


def encrypted_ranges(original_size, interval):
    """암호화된 구간 [(시작, 끝), ...]. 끝은 포함하지 않는다.
    각 주기의 첫 블록(0, I, 2I, ...)과 마지막 블록이다."""
    if original_size <= 0:
        return []
    block_count = math.ceil(original_size / BLOCK)
    chosen = set(range(0, block_count, max(1, interval))) | {block_count - 1}
    return [(k * BLOCK, min((k + 1) * BLOCK, original_size)) for k in sorted(chosen)]


def overlaps(start, end, ranges):
    """[start, end) 가 구간 목록 중 하나와 한 바이트라도 겹치는가"""
    return any(start < r_end and end > r_start for r_start, r_end in ranges)


# ---------------------------------------------------------------- 2. 로컬 헤더 카빙
def read_local_header(data, pos):
    """pos 에 로컬 헤더가 있으면 엔트리 dict, 그럴듯하지 않으면 None.

    압축 데이터나 암호문 안에도 우연히 PK\\x03\\x04 가 나올 수 있어서 필드 값을 검사한다.
    """
    if pos + 30 > len(data):
        return None
    (_, version, flags, method, _time, _date, crc, csize, usize,
     name_len, extra_len) = LOCAL_HEADER.unpack_from(data, pos)
    if method not in (0, 8):                     # 0 = 무압축, 8 = deflate
        return None
    if flags & 0x0001 or (version & 0xFF) > 63:  # 암호화 ZIP, 말이 안 되는 버전
        return None
    if not 0 < name_len <= 512:
        return None
    data_offset = pos + 30 + name_len + extra_len
    if data_offset > len(data):
        return None
    raw_name = data[pos + 30:pos + 30 + name_len]
    try:
        name = raw_name.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if any(ord(ch) < 0x20 for ch in name) or name.endswith("/"):
        return None
    return {
        "name": name,
        "header_offset": pos,                    # 로컬 헤더가 시작하는 위치
        "data_offset": data_offset,              # 압축 데이터가 시작하는 위치
        "method": method,
        "crc32": crc,
        "compressed_size": csize,
        "original_size": usize,
        "has_descriptor": bool(flags & 0x0008),  # True 면 크기·CRC 가 데이터 뒤에 적혀 있음 (헤더 값은 0)
    }


def find_entries(data, end=None):
    """파일 전체에서 로컬 헤더를 찾는다. 목차(중앙 디렉터리)는 쓰지 않는다.
    end 를 주면 그 위치 앞에서 시작하는 헤더만 본다 (피해 문서의 푸터 영역 제외)."""
    limit = len(data) if end is None else min(end, len(data))
    entries = []
    pos = data.find(LOCAL_SIG)
    while pos != -1 and pos < limit:
        entry = read_local_header(data, pos)
        if entry is not None:
            entries.append(entry)
        pos = data.find(LOCAL_SIG, pos + 4)
    return entries


# ---------------------------------------------------------------- 3. 부분 해제
def inflate_prefix(compressed):
    """deflate 데이터를 풀 수 있는 데까지 푼다.
    반환: (풀린 바이트, 스트림이 끝까지 정상 종료했는가, 사용한 입력 길이)"""
    engine = zlib.decompressobj(-15)             # -15 = zlib 헤더 없는 raw deflate (ZIP 방식)
    out = bytearray()
    pos = 0
    while pos < len(compressed) and not engine.eof:
        chunk = compressed[pos:pos + 1024]
        try:
            out += engine.decompress(chunk)
        except zlib.error:
            break                                # 여기서부터 손상. 지금까지 풀린 것만 쓴다
        pos += len(chunk) - len(engine.unused_data)
    return bytes(out), engine.eof, pos


# ---------------------------------------------------------------- 혼자 실행: 엔트리 목록 보기
def main():
    root = Path(__file__).resolve().parents[2]
    if len(sys.argv) > 1:
        path = Path(sys.argv[1])
    else:
        found = sorted((root / "dataset" / "sim_medusa_v4").glob("*.hwpx"))
        if not found:
            print("사용법: python modules/common/hwpx_core.py <파일>")
            return 1
        path = found[0]
    data = path.read_bytes()
    entries = find_entries(data)
    print(f"{path.name}  ({len(data):,} B)  찾은 엔트리 {len(entries)}개")
    print(f"{'헤더 위치':>10} {'압축 크기':>10} {'원본 크기':>10}  방식 descriptor  이름")
    for e in entries:
        print(f"{e['header_offset']:>12,} {e['compressed_size']:>12,} {e['original_size']:>12,}  "
              f"{e['method']:>4} {'예' if e['has_descriptor'] else '-':>8}    {e['name']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())