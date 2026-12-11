"""
rhysida.py — Rhysida 간헐 암호화 패턴

규칙 (arXiv 2402.06440 6쪽 식 (1)(2), 7쪽 그림 3 / Gen Digital 7쪽 표 1)
    div = 4                    size >= 4 MiB
          floor(size / 1 MiB)  1 MiB <= size < 4 MiB
          1                    그 외
    오프셋 O = { floor(size / div) * i | i = 0 .. div-1 }, 각 오프셋에서 1 MiB 암호화
    → 1 MiB 미만 전체, 1~2 MiB 앞 1 MiB, 2~3 MiB 2조각, 3~4 MiB 3조각, 4 MiB 이상 4조각

범위: Windows 버전. Linux 버전 규칙은 확인 못 함.
초기 버전은 파일 크기의 상위 32비트를 무시하는 버그가 있었음 (Gen Digital 7쪽). size_bug=True 로 흉내 낸다.
"""
try:
    from .base import merge_params, normalize
except ImportError:
    from base import merge_params, normalize

FAMILY = "rhysida"
FOOTER_SIZE = 0x200 + 4 + 0x200 + 4 + 4   # 암호화된 키 0x200 + 길이 4 + 암호화된 IV 0x200 + 길이 4 + 버전 4(값 1) = 0x40C = 1036 B (Gen Digital, arXiv 그림 3, IONSEC)
PAD_TO = 1                         # AES-256-CTR 이라 파일이 늘지 않음 (arXiv 6쪽)
SOURCES = ["arXiv 2402.06440 6~7쪽", "Gen Digital Rhysida 3·7쪽", "Blog review Rhysida decryption"]

MIB = 1024 * 1024
DEFAULTS = {
    "chunk": MIB,            # 출처: 식 (2), 표 1
    "max_parts": 4,          # 출처: 식 (1)
    "size_bug": False,       # True: 상위 32비트를 버린 크기로 계산 (초기 버전)
}
ASSUMED = {"size_bug 의 실제 동작"}


def rhysida_chunk(size, params=None):
    p = merge_params(DEFAULTS, params, "rhysida_chunk")
    if size <= 0:
        return []
    calc = size & 0xFFFFFFFF if p["size_bug"] else size
    chunk = p["chunk"]
    if calc >= p["max_parts"] * chunk:
        div = p["max_parts"]
    elif calc >= chunk:
        div = calc // chunk
    else:
        div = 1
    if calc < chunk:
        return normalize([(0, calc)], size)
    part = calc // div
    return normalize([(part * i, part * i + chunk) for i in range(div)], size)


MODES = {"rhysida_chunk": rhysida_chunk}
