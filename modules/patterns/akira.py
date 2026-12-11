"""
akira.py — Akira 간헐 암호화 패턴 (2023년 판 기준)

규칙
    파일 크기 <= 2,000,000 B   앞부분 모드(part): 0 번 위치부터 size * percent // 100 바이트      (Avast, Trellix)
    파일 크기 >  2,000,000 B   분산 모드(spot):  구간 여러 개                                     (Avast: 블록 네 개)
        enc_size = size * percent // 100
        percent < 50 이면 n = 3, 구간 2개 / 아니면 n = 5, 구간 4개
        구간 길이 chunk = enc_size // n
        간격      step  = (size - chunk * 구간 수) // n
        0 에서 시작, 다음 구간은 앞 구간이 끝난 뒤 step 만큼 떨어져 시작
      계산식은 Avast 글에서는 그림(이미지)이라 rivitna 의 복호화 스크립트에서 가져왔다.
      2024년 Linux 변종을 분석한 tinyhack 글의 compute_blocks 도 같은 구조다 (percent > 49 면 5등분, 아니면 3등분).

    percent 는 -n (--encryption_percent) 옵션 값. 푸터에 보통 0x32(50)가 들어 있다.
    percent = 50 이면: 작은 파일은 앞 절반, 큰 파일은 파일 크기의 10% 짜리 구간 4개(합 40%).

    검산 (percent 50, 10,000,000 B): chunk 1,000,000, step 1,200,000
        → (0, 1,000,000) (2,200,000, 3,200,000) (4,400,000, 5,400,000) (6,600,000, 7,600,000)

푸터 534 B (rivitna 스크립트, Trellix)
    RSA 로 암호화한 키 512 | 0 채움 12 | 암호화 모드 1 (0 전체, 1 앞부분, 2 분산) | 비율 1 | 원본 크기 8 (리틀엔디언)
    모드·비율·원본 크기가 평문이라 푸터만으로 구간이 정해진다.
    비율 칸의 이름은 자료마다 다르다: rivitna '암호화 비율', Trellix '버전', Avast 'bEncryptType'. 계산식에 비율로 쓰이므로 비율로 읽는다.

범위: 2023년 Windows 판과 같은 방식의 Linux 판. 2024년 Linux 변종(KCipher2 + ChaCha8)은 푸터 구조를 확인하지 못했다.
"""
try:
    from .base import merge_params, normalize
except ImportError:
    from base import merge_params, normalize

FAMILY = "akira"
FOOTER_SIZE = 534            # 512 + 12 + 1 + 1 + 8 (Avast: 534 bytes, rivitna: METADATA_SIZE = 512 + 22)
PAD_TO = 1                   # ChaCha 계열 스트림 암호. 복호화 스크립트가 원본 크기로 자른 뒤 그 자리에서 푼다
SOURCES = [
    "Avast(Gen Digital) Decrypted: Akira ransomware https://www.gendigital.com/blog/insights/research/decrypted-akira-ransomware",
    "rivitna akira_decrypt_file.py https://github.com/rivitna/Malware/blob/main/Akira/akira_decrypt_file.py",
    "Trellix Akira Ransomware https://www.trellix.com/blogs/research/akira-ransomware/",
    "tinyhack Akira Linux/ESXi 2024 https://tinyhack.com/2025/03/13/decrypting-encrypted-files-from-akira-ransomware-linux-esxi-variant-2024-using-a-bunch-of-gpus/",
]

SMALL_LIMIT = 2_000_000      # 출처: Avast "2,000,000 bytes and smaller"
DEFAULTS = {"percent": 50}                              # 출처: 푸터의 0x32, Trellix "encrypted for 50%"
DEFAULTS_AUTO = {"percent": 50, "limit": SMALL_LIMIT}
ASSUMED = {"full.condition", "vm_file"}
# full.condition: 모드 0(전체 암호화)이 언제 쓰이는지 확인 못 함
# vm_file: Porthas 글은 가상머신 파일이면 크기와 상관없이 분산 모드라고 함. HWPX 에는 해당 없어 넣지 않음


def akira_full(size, params=None):
    merge_params({}, params, "akira_full")
    return normalize([(0, size)], size)


def akira_part(size, params=None):
    """앞부분 모드 (mode 1): 0 번 위치부터 size * percent // 100"""
    p = merge_params(DEFAULTS, params, "akira_part")
    if size <= 0:
        return []
    return normalize([(0, size * p["percent"] // 100)], size)


def akira_spot(size, params=None):
    """분산 모드 (mode 2): 구간 2개(percent < 50) 또는 4개"""
    p = merge_params(DEFAULTS, params, "akira_spot")
    if size <= 0:
        return []
    enc_size = size * p["percent"] // 100
    parts, count = (3, 2) if p["percent"] < 50 else (5, 4)
    chunk = enc_size // parts
    step = (size - chunk * count) // parts
    ranges, pos = [], 0
    for _ in range(count):
        ranges.append((pos, pos + chunk))
        pos += chunk + step
    return normalize(ranges, size)


def akira_auto(size, params=None):
    """크기로 모드를 고른다: limit 이하면 앞부분, 넘으면 분산"""
    p = merge_params(DEFAULTS_AUTO, params, "akira_auto")
    mode = akira_part if size <= p["limit"] else akira_spot
    return mode(size, {"percent": p["percent"]})


MODES = {
    "akira_full": akira_full,
    "akira_part": akira_part,
    "akira_spot": akira_spot,
    "akira_auto": akira_auto,
}
