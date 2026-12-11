"""
footer.py — Medusa 푸터(파일 끝 344 B) 읽기 + 변종 간격 추정

    read_footer         푸터에서 원본 크기와 간격을 꺼낸다. 푸터가 없으면 None
    estimate_interval   푸터의 간격을 믿기 어려울 때, 파일에 남은 증거로 간격을 고른다
    locate              위 둘을 묶어 '이 파일의 어디가 암호화됐는지'를 정한다 (다른 모듈은 이것만 쓴다)

간격 추정의 원리 (원본·키 없이 피해 문서만 사용)
    간격을 I 라고 가정하면 암호화 구간이 정해진다. 그 가정이 맞다면
      (가) 찾아낸 로컬 헤더는 암호화 구간 안에 있을 수 없다              → 있으면 '모순'
      (나) CRC-32 가 맞는 엔트리는 암호화 구간과 겹칠 수 없다            → 겹치면 '모순'
      (다) CRC-32 가 틀린 엔트리는 암호화 구간과 겹쳐야 한다             → 안 겹치면 '설명 안 됨'
      (라) 내용이 깨지기 시작한 위치는 첫 암호화 바이트보다 앞일 수 없다  → 앞이면 '설명 안 됨'
           (깨진 위치: 압축 엔트리는 압축 해제 오류 지점, 무압축 JPEG 는 잘못된 마커가 나온 지점)
      (마) 엔트리가 끝난 자리가 평문이면 다음 헤더의 시그니처(PK)가 있어야 한다 → 없으면 '설명 안 됨'
    후보 간격마다 점수(모순 x 2 + 설명 안 됨)를 매겨 가장 낮은 것을 고른다.
    동점이면 푸터 값, 표 값, 작은 간격 순으로 고른다.

    다섯 규칙은 모두 '실제 간격이면 절대 걸리지 않는' 것만 골랐다. 그래서 실제 간격의 점수는 항상 0 이고,
    푸터가 맞으면 추정이 푸터 값을 뒤집지 않는다 (tests/test_footer.py 가 이것을 확인한다).
    한계: 증거가 부족한 문서에서는 틀린 간격도 0 점이 되어 가르지 못한다. 그때는 푸터 값을 그대로 쓴다.

혼자 실행하면 파일 하나의 푸터 정보를 보여 준다:
    python modules/common/footer.py <파일>
"""
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))    # 같은 폴더의 hwpx_core 를 찾기 위해
from hwpx_core import (encrypted_ranges, find_entries,              # noqa: E402
                       inflate_prefix, interval_for, overlaps)

FOOTER_SIZE = 344
SIGNATURE = b"MEDUSA\x00\x00"
CANDIDATES = (1, 2, 4, 8, 16, 32, 64, 128, 256, 512, 1024)


# ---------------------------------------------------------------- 1. 푸터 읽기
def read_footer(data):
    """푸터 배치 (논문 Fig. 5)
        0x00   8 B  'MEDUSA' + 00 00
        0x08   8 B  원본 파일 크기 (리틀엔디언)
        0x10   8 B  간격
        0x18 256 B  암호화된 키
        0x118 64 B  공개 키 해시
    값이 앞뒤가 맞는지는 논문 수식 (3) 으로 확인한다:
        패딩 길이 = 피해 파일 크기 - 344 - 원본 크기   (0 ~ 16 이어야 함)
    """
    if len(data) < FOOTER_SIZE:
        return None
    footer = data[-FOOTER_SIZE:]
    if footer[:8] != SIGNATURE:
        return None
    original_size, interval = struct.unpack_from("<QQ", footer, 8)
    padding_len = len(data) - FOOTER_SIZE - original_size
    if interval < 1 or not 0 <= padding_len <= 16:
        return None
    return {"original_size": original_size, "interval": interval, "padding_len": padding_len}


# ---------------------------------------------------------------- 2. 변종 간격 추정
def error_position(compressed):
    """deflate 데이터를 풀다가 처음 오류가 나는 입력 위치 (64 B 단위). 오류 없이 끝나면 None"""
    engine = zlib.decompressobj(-15)
    for pos in range(0, len(compressed), 64):
        try:
            engine.decompress(compressed[pos:pos + 64])
        except zlib.error:
            return pos
        if engine.eof:
            return None
    return None


JPEG_SEGMENTS = set(range(0xC0, 0xD0)) | set(range(0xDA, 0xF0)) | {0xFE}   # 길이 필드가 붙는 마커


def jpeg_break(body):
    """무압축으로 들어 있는 JPEG 에서 형식이 처음 깨지는 위치. 못 찾으면 None.

    JPEG 의 그림 데이터에서는 FF 다음에 00, D0~D7, 또는 정해진 마커만 올 수 있다.
    암호문은 무작위라서 FF 다음에 아무 값이나 오므로 금방 걸린다.
    """
    if body[:2] != b"\xff\xd8":
        return None
    size, pos = len(body), 2
    while pos + 4 <= size:
        if body[pos] != 0xFF:
            return pos
        marker = body[pos + 1]
        if marker == 0xFF:                       # 채움 바이트
            pos += 1
            continue
        if marker == 0xD9:                       # 그림 끝
            return None
        if marker not in JPEG_SEGMENTS:
            return pos
        length = int.from_bytes(body[pos + 2:pos + 4], "big")
        if length < 2:
            return pos
        pos += 2 + length
        if marker == 0xDA:                       # 그림 데이터 시작: 다음 마커가 나올 때까지 훑는다
            while True:
                pos = body.find(b"\xff", pos)
                if pos < 0 or pos + 1 >= size:
                    return None
                follow = body[pos + 1]
                if follow == 0x00 or 0xD0 <= follow <= 0xD7:
                    pos += 2
                elif follow == 0xFF:
                    pos += 1
                else:
                    break                        # 마커. 바깥 반복문에서 검사
    return None


def collect_evidence(data, content_end):
    """찾아낸 엔트리마다 (헤더 시작, 데이터 시작, 데이터 끝, CRC 가 맞는가, 깨진 위치, 끝난 자리에 시그니처가 있는가)"""
    evidence = []
    for entry in find_entries(data, end=content_end):
        start, size = entry["data_offset"], entry["compressed_size"]
        if entry["has_descriptor"]:
            evidence.append((entry["header_offset"], start, start, None, None, None))
            continue
        end = start + size
        body = data[start:end]
        broken_at = None
        if entry["method"] == 8:
            plain, finished, _ = inflate_prefix(body)
            ok = finished and len(plain) == entry["original_size"] and zlib.crc32(plain) == entry["crc32"]
            if not ok:
                broken_at = error_position(body)
        else:
            ok = len(body) == entry["original_size"] and zlib.crc32(body) == entry["crc32"]
            if not ok:
                broken_at = jpeg_break(body)
        next_signature = data[end:end + 2] == b"PK" if end + 2 <= content_end else None
        evidence.append((entry["header_offset"], start, end, ok, broken_at, next_signature))
    return evidence


def score_ranges(evidence, ranges):
    """암호화 구간 가정 하나의 (모순 수, 설명 안 됨 수). 간격이 아닌 다른 패턴의 구간에도 쓴다 (identify.py)"""
    contradictions = unexplained = 0
    for header, start, end, ok, broken_at, next_signature in evidence:
        if overlaps(header, start, ranges):
            contradictions += 1                          # (가)
            continue
        if ok is True and overlaps(start, end, ranges):
            contradictions += 1                          # (나)
        elif ok is False:
            hits = [max(r_start, start) for r_start, r_end in ranges if r_start < end and r_end > start]
            if not hits:
                unexplained += 1                         # (다)
            elif broken_at is not None and broken_at + 64 < min(hits) - start:
                unexplained += 1                         # (라)
        if next_signature is False and not overlaps(end, end + 2, ranges):
            unexplained += 1                             # (마)
    return contradictions, unexplained


def score(evidence, original_size, interval):
    """간격 가정 하나의 (모순 수, 설명 안 됨 수)"""
    return score_ranges(evidence, encrypted_ranges(original_size, interval))


def estimate_interval(data, original_size, prefer=()):
    """증거에 가장 잘 맞는 간격을 고른다. prefer 는 동점일 때 먼저 고를 값들.
    반환: {"interval", "contradictions", "unexplained", "evidence", "scores"}"""
    content_end = min(len(data), original_size + 16)
    evidence = collect_evidence(data, content_end)
    order = list(dict.fromkeys([p for p in prefer if p and p >= 1] + list(CANDIDATES)))
    scores = {interval: score(evidence, original_size, interval) for interval in order}
    rank = {interval: position for position, interval in enumerate(order)}
    best = min(order, key=lambda i: (scores[i][0] * 2 + scores[i][1], rank[i]))
    return {"interval": best, "contradictions": scores[best][0], "unexplained": scores[best][1],
            "evidence": len(evidence), "scores": scores}


# ---------------------------------------------------------------- 3. 한 번에
def locate(data, estimate="auto"):
    """피해 문서 → 판정에 필요한 정보. Medusa 피해 문서가 아니면 None.

    estimate   "auto"    푸터의 간격이 표 값과 다를 때만 추정 (기본)
               "always"  항상 추정
               "never"   추정하지 않고 푸터 값을 그대로 씀

        original_size     원본 크기
        interval          판정에 쓸 간격
        interval_source   "footer"(푸터 값 그대로) 또는 "estimated"(추정으로 바꿈)
        footer_interval   푸터에 적힌 간격
        table_interval    크기로 본 표 값
        estimation        추정 결과 (추정을 돌렸을 때만, 아니면 None)
        ranges            암호화된 구간 목록
        content_end       문서 내용이 끝나는 위치 (= 푸터 시작)
    """
    info = read_footer(data)
    if info is None:
        return None
    size = info["original_size"]
    info["footer_interval"] = info["interval"]
    info["table_interval"] = interval_for(size)
    info["interval_source"] = "footer"
    info["estimation"] = None
    if estimate == "always" or (estimate == "auto" and info["footer_interval"] != info["table_interval"]):
        result = estimate_interval(data, size, prefer=[info["footer_interval"], info["table_interval"]])
        info["estimation"] = result
        if result["interval"] != info["footer_interval"]:
            info["interval"] = result["interval"]
            info["interval_source"] = "estimated"
    info["ranges"] = encrypted_ranges(size, info["interval"])
    info["content_end"] = len(data) - FOOTER_SIZE
    return info


def main():
    root = Path(__file__).resolve().parents[2]
    if len(sys.argv) > 1:
        path = Path(sys.argv[1])
    else:
        found = sorted((root / "dataset" / "sim_medusa_v4").glob("*.hwpx"))
        if not found:
            print("사용법: python modules/common/footer.py <파일>")
            return 1
        path = found[0]
    data = path.read_bytes()
    info = locate(data, estimate="always")
    print(f"{path.name}  ({len(data):,} B)")
    if info is None:
        print("  Medusa 푸터 없음 (감염된 파일이 아님)")
        return 0
    encrypted = sum(end - start for start, end in info["ranges"])
    print(f"  원본 크기 {info['original_size']:,} B, 패딩 {info['padding_len']} B")
    print(f"  간격: 푸터 {info['footer_interval']}, 표 {info['table_interval']} → 사용 {info['interval']} ({info['interval_source']})")
    result = info["estimation"]
    print(f"  추정: 증거 엔트리 {result['evidence']}개")
    for interval, (contradictions, unexplained) in sorted(result["scores"].items()):
        mark = "  ← 선택" if interval == result["interval"] else ""
        print(f"    I={interval:<5} 모순 {contradictions:>4}, 설명 안 됨 {unexplained:>4}{mark}")
    print(f"  암호화 구간 {len(info['ranges'])}개, 합계 {encrypted:,} B")
    return 0


if __name__ == "__main__":
    sys.exit(main())