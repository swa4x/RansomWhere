"""
play.py — Play(PlayCrypt) 간헐 암호화 패턴

청크 크기는 0x100000 B (1 MiB). 어느 청크를 암호화하는지는 자료가 서로 다르다. 둘 다 모드로 둔다.

    play_alternate   청크를 하나 걸러 하나씩, 파일 끝까지 암호화
                     출처: SentinelOne (샘플을 실행해 관찰), 호주 사이버보안센터 권고문
    play_firstlast   1 MiB 미만: 전체 / 1 MiB ~ 0x500000: 청크 단위로 끝까지(= 전체) / 0x500000 초과: 첫 청크와 마지막 청크만
                     출처: Chuong Dong (정적 분석)

두 자료 모두 '암호화할 청크 수'를 2개(0x3fffffff 이하), 3개(0x27fffffff 이하), 5개(그 초과)로 적는다.
HWPX 크기(수십 MB 이하)는 항상 2개 구간에 해당하는데, 이 개수가 위 두 규칙과 어떻게 맞물리는지는 자료에 없다.

푸터 0x428 (1064) B (Chuong Dong)
    footer_marker_head 16 | last_chunk_size 2 | skip_chunks 2 | large_file_flag 2 | small_file_flag 2 |
    default_chunk_size 4 | footer_marker_tail 4 (= footer_marker_head 의 xxHash32) |
    encrypted_chunk_count 8 | encrypted_symmetric_key 1024
    파일 끝으로 이동한 뒤 기록한다. 원본 크기 칸은 없다.

범위: 2022년 Windows 판.
"""
try:
    from .base import merge_params, normalize
except ImportError:
    from base import merge_params, normalize

FAMILY = "play"
FOOTER_SIZE = 0x428          # 16 + 2 + 2 + 2 + 2 + 4 + 4 + 8 + 1024 (Chuong Dong 의 푸터 표)
PAD_TO = 1                   # 가정: AES-GCM(기본) 또는 CBC 인데 패딩이나 태그가 파일에 붙는지 자료에 없음
SOURCES = [
    "Chuong Dong PLAY Ransomware https://www.chuongdong.com/reverse%20engineering/2022/09/03/PLAYRansomware/",
    "SentinelOne Crimeware Trends https://www.sentinelone.com/labs/crimeware-trends-ransomware-developers-turn-to-intermittent-encryption-to-evade-detection/",
    "ASD ACSC #StopRansomware: Play https://www.cyber.gov.au/advisory/stopransomware-play-ransomware",
]

CHUNK = 0x100000             # 출처: Chuong Dong default_chunk_size, SentinelOne
LARGE_LIMIT = 0x500000       # 출처: Chuong Dong "larger than 0x500000"
DEFAULTS = {"chunk": CHUNK}
DEFAULTS_FIRSTLAST = {"chunk": CHUNK, "large_limit": LARGE_LIMIT}
ASSUMED = {"rule", "pad_to", "original_size", "footer_marker", "firstlast.last_chunk", "firstlast.middle"}
# rule: 하나 걸러 암호화(관찰)와 첫·마지막만 암호화(정적 분석) 중 어느 쪽인지 확정 못 함
# original_size: 푸터에 원본 크기가 없어 '파일 크기 - 0x428' 로 본다
# footer_marker: 표식 16 B 의 실제 값은 자료의 그림에만 있어 확인 못 함
# firstlast.last_chunk: '마지막 청크'를 청크 경계에 맞춘 나머지로 봄 (끝에서 1 MiB 가 아니라)
# firstlast.middle: 1 MiB ~ 0x500000 의 '청크 단위로 끝까지'를 전체 암호화로 봄


def play_alternate(size, params=None):
    """청크를 하나 걸러 하나씩 끝까지: [0, c) [2c, 3c) [4c, 5c) ..."""
    p = merge_params(DEFAULTS, params, "play_alternate")
    chunk = p["chunk"]
    if size <= 0 or chunk <= 0:
        return []
    return normalize([(pos, pos + chunk) for pos in range(0, size, 2 * chunk)], size)


def play_firstlast(size, params=None):
    """large_limit 이하면 전체, 넘으면 첫 청크와 마지막 청크"""
    p = merge_params(DEFAULTS_FIRSTLAST, params, "play_firstlast")
    chunk = p["chunk"]
    if size <= 0 or chunk <= 0:
        return []
    if size <= p["large_limit"]:
        return normalize([(0, size)], size)
    last = (size - 1) // chunk * chunk                   # 마지막 청크의 시작 (청크 경계)
    return normalize([(0, chunk), (last, size)], size)


MODES = {
    "play_alternate": play_alternate,
    "play_firstlast": play_firstlast,
}
