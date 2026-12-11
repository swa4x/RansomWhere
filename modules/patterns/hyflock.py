"""
hyflock.py — HYFLOCK 앞부분 암호화 패턴 (2026년 10월 17일 빌드 기준)

규칙 (Check Point "HYFLOCK – From Underground Recruitment to Public Extortion" 5.2절, 12쪽)
    수집된 암호화 파일 17개 가운데 큰 파일 14개는 앞 4,096 B 만, 작은 파일 3개는 전체가 암호화됐다.
    설정값 full_mode=true, encrypt_ratio=100 인데도 큰 파일은 전체가 암호화되지 않았다 → 설정값으로 구간을 추정하지 않는다.

트레일러 556 B (같은 절, 그림 3). 원본 길이의 본문 뒤에 붙는다.
    암호화된 앞부분 길이 8 | 파일별 IV 16 | 표식 "HFLKEY01" 8 | 실행 ID 12 | RSA 로 감싼 대칭키 512
    암호화된 길이가 평문으로 들어 있어 판별 쪽은 그 값을 그대로 쓴다.

범위: 10월 17일 빌드만. 그 전 10월 빌드는 '본문 + 24 B 길이·nonce 기록'이라고만 나와 있어 만들지 않았다.
"""
try:
    from .base import merge_params, normalize
except ImportError:
    from base import merge_params, normalize

FAMILY = "hyflock"
FOOTER_SIZE = 556            # 8 + 16 + 8 + 12 + 512 (보고서 그림 3)
PAD_TO = 1                   # AES 카운터 모드, 본문은 원본 길이 그대로 (보고서 5.1, 5.2절)
SOURCES = [
    "Check Point HYFLOCK 보고서 (2026-10) 5.2절 https://checkpoint.cyberint.com/hubfs/HYFLOCK%20-%20From%20Underground%20Recruitment%20to%20Public%20Extortion.pdf",
    "Check Point 블로그 (2026-11-04) https://blog.checkpoint.com/security/hyflock-ransomware-evolves-with-new-builds-and-encryption-weaknesses/",
]

DEFAULTS = {
    "n": 4096,               # 출처: "first 4,096 bytes encrypted"
    "small_limit": 4096,     # 가정: 이 크기 이하면 전체 암호화. 보고서에 기준 크기가 없다
}
ASSUMED = {"small_limit", "length_byte_order"}
# small_limit: '작은 파일 3개는 전체 암호화'의 기준 크기를 모름. 판별·복구는 트레일러의 길이를 읽으므로 영향이 없고 시뮬레이터만 이 값을 쓴다
# length_byte_order: 트레일러의 길이 8 B 가 리틀엔디언인지 보고서에 없음. 리틀엔디언으로 만들고, 읽을 때는 둘 다 받아들인다


def hyflock_prefix(size, params=None):
    """앞 n 바이트. small_limit 이하 파일은 전체"""
    p = merge_params(DEFAULTS, params, "hyflock_prefix")
    if size <= 0:
        return []
    return normalize([(0, size if size <= p["small_limit"] else p["n"])], size)


MODES = {"hyflock_prefix": hyflock_prefix}
