"""
medusa.py — Medusa 간헐 암호화 패턴 (기준 구현: 다른 패밀리는 이 파일 모양을 따라 만든다)

규칙 (Medusa 논문 Table 2)
    4096 B 블록 단위. 간격 I 블록마다 첫 블록(0, I, 2I, ...)과 마지막 블록을 암호화한다.
    I 는 파일 크기로 정해진다: 8KB 미만 1, 1MB 미만 4, 20MB 미만 512, 그 이상 size // 1228800.

이 함수는 modules/common/hwpx_core.encrypted_ranges 와 같은 결과를 내야 한다 (tests/test_patterns.py 가 확인).
"""
try:
    from .base import merge_params, normalize
except ImportError:                      # 폴더를 sys.path 에 넣고 import 할 때
    from base import merge_params, normalize

FAMILY = "medusa"
FOOTER_SIZE = 344            # 파일 끝에 붙는 푸터 (구간에는 넣지 않는다)
PAD_TO = 16                  # 마지막 블록이 PKCS7 패딩으로 16 의 배수까지 늘어남 (1~16 B)
SOURCES = ["Medusa 논문 Table 2, Fig. 5"]

DEFAULTS = {
    "block": 4096,           # 출처: 논문
    "interval": None,        # None 이면 크기로 정함. 변종 실험 때만 직접 넣는다
}
ASSUMED = set()              # '확인 못 함'이라 가정한 것 (설정 키 또는 규칙 이름)


def interval_for(size):
    if size < 8 * 1024:
        return 1
    if size < 1024 * 1024:
        return 4
    if size < 20 * 1024 * 1024:
        return 512
    return max(1, size // 1228800)


def medusa_interval(size, params=None):
    """Medusa: 간격 I 블록마다 1블록 + 마지막 블록"""
    p = merge_params(DEFAULTS, params, "medusa_interval")
    if size <= 0:
        return []
    block = p["block"]
    interval = p["interval"] or interval_for(size)
    count = -(-size // block)
    chosen = set(range(0, count, interval)) | {count - 1}
    return normalize([(k * block, (k + 1) * block) for k in chosen], size)


MODES = {"medusa_interval": medusa_interval}
