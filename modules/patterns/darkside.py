"""
darkside.py — DarkSide 앞부분 암호화 패턴

규칙
    블록은 0x80000 B (512 KB). 설정의 암호화 모드에 따라 블록 뒤에 건너뛰는 값이 다르다.   (Chuong Dong, v1.8.6.2)
        FULL  건너뛰지 않고 다음 블록으로 → 파일 전체
        FAST  -1 → 첫 블록만
        AUTO  파일 크기에 따라 바뀜 (규칙 확인 못 함)
    Sophos 의 파일 동작 기록: 0.5 MB 를 64 KB 단위로 읽고 쓴 뒤 144 B 를 파일 끝에 붙인다. 비교표에는 "Partial, 512 KB".
    설정값 1 = FULL, 2 = FAST, 그 밖 = AUTO                                               (Acronis)

푸터 144 B (0x90)   (Chuong Dong, Sophos)
    RSA-1024 로 암호화한 Salsa20 행렬 128 | 그 128 B 의 체크섬 16
    랜섬웨어도 파일 끝 0x90 B 를 읽어 체크섬이 맞으면 이미 암호화된 파일로 본다.
    체크섬은 시드 0xDEADBEEF 로 시작하는 CRC32 계열 함수인데, 반복 횟수와 출력 순서를 확인하지 못해 판별에 쓰지 않는다.
"""
try:
    from .base import merge_params, normalize
except ImportError:
    from base import merge_params, normalize

FAMILY = "darkside"
FOOTER_SIZE = 144            # 128 + 16 (Chuong Dong: 0x90, Sophos: 144-byte decryption blob)
PAD_TO = 1                   # Salsa20 스트림(XOR)이라 길이가 변하지 않는다 (Chuong Dong)
SOURCES = [
    "Chuong Dong Darkside Ransomware (v1.8.6.2) https://www.chuongdong.com/reverse%20engineering/2021/05/06/DarksideRansomware/",
    "Sophos BlackMatter ransomware emerges from the shadow of DarkSide https://www.sophos.com/en-us/blog/blackmatter-ransomware-emerges-from-the-shadow-of-darkside",
    "Acronis DarkSide ransomware https://www.acronis.com/en-us/blog/posts/darkside-ransomware/",
]

BLOCK = 0x80000              # 출처: Chuong Dong "0x80000 bytes", Sophos "512 KB"
DEFAULTS = {"block": BLOCK}
ASSUMED = {"auto", "small_file", "checksum"}
# auto: AUTO 모드의 크기별 규칙을 확인 못 해 만들지 않았다
# small_file: 블록보다 작은 파일은 전체가 암호화된다고 봄 (원문에 명시 없음)
# checksum: 푸터 체크섬의 계산법을 확인 못 함. 시뮬레이터는 가짜 값을 넣는다


def darkside_fast(size, params=None):
    """FAST: 첫 블록만"""
    p = merge_params(DEFAULTS, params, "darkside_fast")
    if size <= 0:
        return []
    return normalize([(0, p["block"])], size)


def darkside_full(size, params=None):
    """FULL: 파일 전체"""
    merge_params({}, params, "darkside_full")
    return normalize([(0, size)], size)


MODES = {"darkside_fast": darkside_fast, "darkside_full": darkside_full}
