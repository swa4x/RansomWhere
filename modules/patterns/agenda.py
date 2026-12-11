"""
agenda.py — Agenda(Qilin) 간헐 암호화 패턴 (2022 Rust 변종)

규칙 (Trend Micro Agenda Rust KO, 6쪽 표 2, 7~10쪽 그림 12~16)
    fast            앞 fast x 0x200000 바이트                                     (그림 12, 13)
    n, p (percent)  n x 0x200000 암호화, 파일 크기의 p% 건너뜀, 반복              (그림 14~16)
                    p% 는 '건너뛰는 양': 그림 16 에서 0x200000 ~ 0x2D70B1 이 평문 'A' 로 남음
                    (그림 16 설명의 '암호화되었습니다'는 틀린 설명)
                    건너뛰는 양 = (원본 크기 // 100) x p
                      검산: 글의 Total size 88,082,336 은 꼬리 512 B 가 붙은 크기.
                            원본 88,081,824 // 100 = 880,818 (그림 16 의 관측값과 같음)
    Dark Atlas 샘플 (내장 구성 n=10, p=5): 단위가 1 MiB, 실제로 바뀌는 길이는 (n+1) MiB,
                    건너뛰는 양에 1 MiB 미만 비트가 있으면 1 MiB 비트를 OR. 다음 구간 시작은 n MiB 기준.
                    → agenda_percent 에 {"n": 10, "p": 5, "unit": MIB, "overrun": 1, "gap_or_unit": True}
                      예: 30 MiB → 간격 1,572,860, 시작 0 / 12,058,620 / 24,117,240
    skip, step      step 바이트 암호화, skip 바이트 건너뜀, 반복                  (표 2)

범위: 2022 Rust 변종 (Trend Micro). 2026 빌드(derp.ca)와 Qilin.B 는 확인 못 함.
"""
try:
    from .base import merge_params, normalize
except ImportError:
    from base import merge_params, normalize

FAMILY = "agenda"
FOOTER_SIZE = 512            # 2022 샘플: 키 32 + nonce 12 + 구간 8 + 간격 8 을 RSA-4096 OAEP 로 감싼 512 B, 표시 문자열 없음 (Dark Atlas)
                             # 2026 빌드는 끝에 "-----END CIPHERTEXT BLOCK-----" 30 B 가 있고 길이는 자료마다 다름 (derp.ca 550 B 고정 / Malware Cake Factory 가변)
PAD_TO = 1                   # AES-256-CTR 또는 ChaCha20 이라 파일이 늘지 않음 (Group-IB, ASEC)
SOURCES = ["Trend Micro Agenda Rust (KO) 5~10쪽", "Dark Atlas (2022 Rust 샘플)", "SentinelOne Agenda", "Malware Cake Factory", "derp.ca (2026 빌드)"]

UNIT = 0x200000              # 2 MiB. 출처: Trend Micro 표 2, 그림 13
MIB = 0x100000               # Dark Atlas 샘플의 단위 (n=10 이 10 MiB). 샘플마다 달라 설정으로 둠

DEFAULTS_FAST = {"fast": 1, "unit": UNIT}             # 출처: 그림 12 예시 값
DEFAULTS_PERCENT = {
    "n": 1, "p": 1, "unit": UNIT,     # 출처: 그림 14 예시 값
    "overrun": 0,                     # 구간 끝에서 더 바뀌는 단위 수. Dark Atlas 샘플은 1 (10 MiB 설정인데 11 MiB 가 바뀜)
    "gap_or_unit": False,             # True: 건너뛰는 양에 unit 미만 비트가 있으면 unit 비트를 OR (Dark Atlas)
}
DARK_ATLAS = {"n": 10, "p": 5, "unit": MIB, "overrun": 1, "gap_or_unit": True}   # Dark Atlas 샘플의 내장 구성
DEFAULTS_SKIPSTEP = {"skip": 0x100000, "step": 0x100000}   # 가정: 0 이 아닌 실제 사례를 찾지 못해 임의 값
ASSUMED = {"unit", "skipstep.skip/step"}
# unit: Trend Micro 샘플은 2 MiB, Dark Atlas 샘플은 1 MiB. 둘 다 분석 근거가 있어 설정으로 둠


def _repeat(size, encrypt, skip):
    if encrypt <= 0:
        return []
    ranges, pos = [], 0
    while pos < size:
        ranges.append((pos, pos + encrypt))
        pos += encrypt + skip
    return ranges


def agenda_fast(size, params=None):
    p = merge_params(DEFAULTS_FAST, params, "agenda_fast")
    return normalize([(0, p["fast"] * p["unit"])], size) if size > 0 else []


def agenda_percent(size, params=None):
    """n x unit 암호화, (원본 크기 // 100) x p 건너뜀, 반복"""
    p = merge_params(DEFAULTS_PERCENT, params, "agenda_percent")
    if size <= 0:
        return []
    unit, step = p["unit"], p["n"] * p["unit"]
    if step <= 0:
        return []
    gap = size // 100 * p["p"]
    if p["gap_or_unit"] and gap & (unit - 1):
        gap |= unit
    changed = step + p["overrun"] * unit         # 실제로 바뀌는 길이. 다음 시작은 step 기준
    ranges, pos = [], 0
    while pos < size:
        ranges.append((pos, pos + changed))
        pos += step + gap
    return normalize(ranges, size)


def agenda_skipstep(size, params=None):
    p = merge_params(DEFAULTS_SKIPSTEP, params, "agenda_skipstep")
    if p["step"] <= 0:
        raise ValueError("agenda_skipstep: step=0 이면 이 모드를 쓰지 않는 설정 (실제 샘플은 skip=0, step=0)")
    return normalize(_repeat(size, p["step"], p["skip"]), size) if size > 0 else []


MODES = {
    "agenda_fast": agenda_fast,
    "agenda_percent": agenda_percent,
    "agenda_skipstep": agenda_skipstep,
}
