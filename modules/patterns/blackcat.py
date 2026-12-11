"""
blackcat.py — BlackCat(ALPHV) 간헐 암호화 패턴

규칙 (VB2022 Milenkoski, 4쪽 표 1, 5쪽 그림 3·4, 6쪽 그림 5)
    Full                        전부
    HeadOnly [N]                앞 N 바이트
    DotPattern [N, Y]           처음부터 N 암호화, Y 건너뜀, 반복
    SmartPattern [N, P]         앞 N 바이트 + 나머지를 '나머지의 10%' 크기 블록으로 나누고 각 블록 앞 P%
                                    B = (size - N) * 10 / 100,  Z = B * P / 100     (그림 3)
    AdvancedSmartPattern [N,P,B] 앞 N 바이트 + 나머지를 B 개 블록으로 나누고 각 블록 앞 P%
                                    X = (size - N) / B,          Z = X * P / 100     (그림 3)
    Auto                        확장자가 목록(그림 4)에 있으면 Full, 아니면 크기로 고름 (그림 5)
        size <= 10MB             Full
        10MB < size <= 100MB     AdvancedSmartPattern[10485760, 30, 2]
        100MB < size <= 1GB      AdvancedSmartPattern[25165824, 10, 5]
        1GB < size <= 10GB       AdvancedSmartPattern[104857600, 5, 10]
        10GB < size <= 100GB     DotPattern[104857600, size/10 - 100MB]
        100GB < size <= 1TB      DotPattern[104857600, size/20 - 100MB]
        1TB < size               DotPattern[104857600, size/30 - 100MB]
    HWPX 는 확장자 목록에 없으므로 크기 규칙을 따른다 (10MB 이하는 Full → 복구 대상 아님).

범위: Sphynx 이전 (VB2022 기준). Sphynx 의 값은 확인 못 함.
"""
try:
    from .base import merge_params, normalize
except ImportError:
    from base import merge_params, normalize

FAMILY = "blackcat"
FOOTER_SIZE = 268            # 표식 4 + RSA-2048 로 암호화한 JSON 256 + 길이 00 00 01 00 + 같은 표식 4 (d01a, VB2022 그림 6, 7)
                             # 출처가 합계를 직접 적지는 않음 (필드 크기를 더한 값)
PAD_TO = 1                   # AES-128-CTR 또는 ChaCha20 이라 파일이 늘지 않음 (VB2022, Group-IB)
SOURCES = ["VB2022 Milenkoski 4~7쪽", "Group-IB BlackCat 14~16쪽", "SecurityScorecard (링크만)", "CyberArk White Phoenix (링크만)"]

MB = 1024 * 1024             # 그림 5 의 'MB' 는 MiB 로 봄: 첫 행 N=10485760 이 10 MiB 이기 때문 (가정)
GB = 1024 * MB
TB = 1024 * GB

FULL_EXTENSIONS = {          # 그림 4 (16개)
    "sql", "txt", "doc", "rtf", "pdf", "xls", "xlsx", "jpg",
    "jpeg", "png", "gif", "webp", "tiff", "psd", "raw", "bmp",
}

DEFAULTS_HEAD = {"n": 1 * MB}                          # 가정: 기본값 확인 못 함 (최윤희 조사 결과로 바꾸기)
DEFAULTS_DOT = {"n": 1 * MB, "y": 9 * MB}              # 가정: 단독 모드 기본값 확인 못 함
DEFAULTS_SMART = {"n": 10485760, "p": 10}              # 출처: 공개된 구성 예시 [10485760, 10] (HC3, Group-IB). Varonis 는 [31457280, 10] 도 관측
DEFAULTS_ADVANCED = {"n": 10485760, "p": 30, "b": 2}   # 출처: 그림 5 의 10MB~100MB 행
DEFAULTS_AUTO = {
    "extension": None,       # 확장자 (점 없이, 예: "hwpx"). None 이면 목록에 없는 것으로 봄
    "mb": MB,                # 그림 5 의 기준 크기 단위. 1048576(MiB, 기본) 또는 1000000(MB). 확인 못 해 설정으로 둠
}
ASSUMED = {"headonly.n", "dotpattern.n/y", "mb_is_mib", "integer_rounding"}


def _repeat(size, n, y, start=0):
    """start 부터 N 암호화, Y 건너뜀 반복"""
    if n <= 0:
        return []
    ranges, pos = [], start
    while pos < size:
        ranges.append((pos, pos + n))
        pos += n + y
    return ranges


def _head_and_blocks(size, n, block, z, count):
    """앞 N + (블록 크기 block, 각 블록 앞 z 바이트) x count. 나눗셈 나머지는 버림 (가정)"""
    ranges = [(0, n)]
    if block > 0 and z > 0:
        ranges += [(n + k * block, n + k * block + z) for k in range(count)]
    return ranges


def blackcat_full(size, params=None):
    merge_params({}, params, "blackcat_full")
    return [(0, size)] if size > 0 else []


def blackcat_headonly(size, params=None):
    p = merge_params(DEFAULTS_HEAD, params, "blackcat_headonly")
    return normalize([(0, p["n"])], size) if size > 0 else []


def blackcat_dotpattern(size, params=None):
    p = merge_params(DEFAULTS_DOT, params, "blackcat_dotpattern")
    return normalize(_repeat(size, p["n"], p["y"]), size) if size > 0 else []


def blackcat_smartpattern(size, params=None):
    p = merge_params(DEFAULTS_SMART, params, "blackcat_smartpattern")
    if size <= 0:
        return []
    rest = max(0, size - p["n"])
    block = rest * 10 // 100
    z = block * p["p"] // 100
    return normalize(_head_and_blocks(size, p["n"], block, z, 10), size)


def blackcat_advancedsmartpattern(size, params=None):
    p = merge_params(DEFAULTS_ADVANCED, params, "blackcat_advancedsmartpattern")
    if size <= 0:
        return []
    rest = max(0, size - p["n"])
    block = rest // p["b"]
    z = block * p["p"] // 100
    return normalize(_head_and_blocks(size, p["n"], block, z, p["b"]), size)


def blackcat_auto(size, params=None):
    """Auto: 확장자 목록 → Full, 아니면 크기 규칙 (그림 5)"""
    p = merge_params(DEFAULTS_AUTO, params, "blackcat_auto")
    if size <= 0:
        return []
    mb = p["mb"]
    kilo = 1024 if mb == MB else 1000
    gb, tb = kilo * mb, kilo * kilo * mb
    ext = (p["extension"] or "").lower().lstrip(".")
    if ext in FULL_EXTENSIONS or size <= 10 * mb:
        return blackcat_full(size)
    if size <= 100 * mb:
        return blackcat_advancedsmartpattern(size, {"n": 10485760, "p": 30, "b": 2})
    if size <= 1 * gb:
        return blackcat_advancedsmartpattern(size, {"n": 25165824, "p": 10, "b": 5})
    if size <= 10 * gb:
        return blackcat_advancedsmartpattern(size, {"n": 104857600, "p": 5, "b": 10})
    if size <= 100 * gb:
        step = size // 10 - 100 * mb
    elif size <= 1 * tb:
        step = size // 20 - 100 * mb
    else:
        step = size // 30 - 100 * mb
    return blackcat_dotpattern(size, {"n": 104857600, "y": step})


MODES = {
    "blackcat_full": blackcat_full,
    "blackcat_headonly": blackcat_headonly,
    "blackcat_dotpattern": blackcat_dotpattern,
    "blackcat_smartpattern": blackcat_smartpattern,
    "blackcat_advancedsmartpattern": blackcat_advancedsmartpattern,
    "blackcat_auto": blackcat_auto,
}
