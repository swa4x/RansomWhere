"""
royal.py — Royal 간헐 암호화 패턴 (예시: 출처·가정 표시 방법을 보여 주려고 함께 넣음)

규칙 (Trend Micro, Royal Linux ESXi 분석 KO PDF 8~9쪽 그림 12~16)
    1. 파일 크기를 16 의 배수로 올린다: R = ROUNDUP(size, 16)              (그림 12, 16)
    2. R <= 5,245,000 이거나 -ep 가 100 이면 전체 암호화                       (그림 13)
    3. 아니면 10 번 반복: N 바이트 암호화, M 바이트 건너뜀                     (그림 13, 16)
         N = ROUNDDOWN((X / 10.0) * (R / 100.0), 16)      ← 실수 나눗셈 (그림 14)
         M = ROUNDDOWN(((100 - X) / 10.0) * (R / 100.0), 16)
       1,024,000 은 읽기 버퍼 크기라 패턴에 영향 없음 (그림 15, 16)
    -ep(X) 기본값 50, 0 이하 또는 100 초과면 50 (같은 글 7쪽)

구간은 원본 크기(size) 기준으로 자른다. ROUNDUP 으로 늘어난 바이트는 원본에 없으므로 빠진다.
"""
try:
    from .base import merge_params, normalize, round_down, round_up
except ImportError:
    from base import merge_params, normalize, round_down, round_up

FAMILY = "royal"
FOOTER_SIZE = 528            # RSA 로 암호화한 키와 IV 512 + 크기 8 + -ep 값 8 (소만사 7쪽 표 6, Trend Micro 0x210, Trellix)
                             # 크기 8 B 의 의미는 자료가 갈림: 원본 크기(소만사, Trellix) / 암호화된 파일 크기(Cybereason, Trend Micro)
                             # 전체 암호화된 파일은 -ep 칸에 100 이 들어감
PAD_TO = 16                  # 암호화 전에 파일을 16 의 배수까지 0 으로 채움
SOURCES = ["Trend Micro Royal Linux ESXi (KO) 7~9쪽", "소만사 Royal 202302 7쪽"]

DEFAULTS = {
    "percent": 50,           # -ep 값 X. 출처: Trend Micro 7쪽
    "full_limit": 5_245_000, # 출처: 그림 13
    "rounds": 10,            # 출처: 그림 13, 16 (v22 = 10)
}
ASSUMED = {"skip_after_encrypt"}   # 암호화 루틴 그림에서 건너뛰는 줄이 잘려 '암호화 → 건너뜀' 순서는 본문 설명 기준


def royal_partial(size, params=None):
    """Royal: 작은 파일은 전체, 큰 파일은 (N 암호화, M 건너뜀) x 10"""
    p = merge_params(DEFAULTS, params, "royal_partial")
    if size <= 0:
        return []
    x = p["percent"]
    if x <= 0 or x > 100:
        x = 50
    rounded = round_up(size, 16)
    if rounded <= p["full_limit"] or x == 100:
        return [(0, size)]
    n = round_down(int((x / 10.0) * (rounded / 100.0)), 16)
    m = round_down(int(((100 - x) / 10.0) * (rounded / 100.0)), 16)
    ranges, pos = [], 0
    for _ in range(p["rounds"]):
        if pos >= rounded:
            break
        ranges.append((pos, pos + n))
        pos += n + m
    return normalize(ranges, size)


MODES = {"royal_partial": royal_partial}
