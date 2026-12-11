"""
lockbit.py — LockBit 앞부분 암호화 패턴 (2.0 기준)

규칙 (LockBit 2.0)
    파일의 첫 4 KB (0x1000 B) 만 암호화하고 나머지는 그대로 둔다        (Microsoft, Trend Micro, Splunk, Sophos)
    보통 파일은 첫 청크 하나만 암호화한다. .rar, .zip, .db 같은 확장자는 크기에 따라 청크를 4 ~ 512개로 늘려
    1 MB 마다 하나씩 암호화한다 (Chuong Dong). 원문 목록 전체를 확인하지 못했고 .hwpx 는 들지 않는다고 본다.

푸터 0x200 (512) B   (Microsoft: 원본 크기 뒤에 0x200 B 를 덧붙인다)
    IV, AES 키, 원본 파일 크기, AES 블록 크기가 암호화된 채로 들어 있다. 표식은 없다.
    출처가 한 건이고 안쪽 필드 배치는 확인하지 못했다. 1.x 판은 0x610 B 라는 자료가 있어 판마다 다르다.

만들지 않은 판과 이유
    LockBit 3.0 (Black)  앞부분 전용이 아니다. 0x20000 B 청크를 before / skip / after 그룹으로 나눠 before 와 after 만
                         암호화하고, 그룹별 청크 수는 파일 크기로 정한다 (Calif). 그 크기별 표가 원문에서 그림으로만 실려 있어
                         값을 얻지 못했다. 그룹 개수는 푸터의 암호화된 부분에 있어 피해 파일에서 읽을 수도 없다.
                         청크 크기도 자료가 갈린다 (Calif 와 그 복호화 도구 0x20000 / 이스라엘 국가사이버국 0x200000).
                         표를 얻으면 lockbit_groups 로 추가한다: https://calif.io/research/lockbit-v3 의 Grouping algorithm, Appendix E
    LockBit 5.0          0x5000000 B 를 기준으로 방식이 갈린다는 것만 글에 있고, 암호화 비율과 꼬리 필드 크기는 그림에 있다 (ASEC).
    LockBit-NG-Dev       fast 모드가 첫 0x1000 B 로 2.0 과 같다 (Trend Micro). 푸터를 확인하지 못해 따로 만들지 않았다.
"""
try:
    from .base import merge_params, normalize
except ImportError:
    from base import merge_params, normalize

FAMILY = "lockbit"
FOOTER_SIZE = 0x200          # 출처: Microsoft "Appends some data at the end of the original file size (0x200 bytes)"
PAD_TO = 1                   # 가정: 첫 4 KB 는 16 의 배수라 AES-CBC 여도 길이가 변하지 않는다고 봄
SOURCES = [
    "Microsoft LockBit 2.0 ransomware bugs and database recovery (Part 1) https://techcommunity.microsoft.com/t5/microsoft-security-experts-blog/part-1-lockbit-2-0-ransomware-bugs-and-database-recovery/ba-p/3254354",
    "Chuong Dong LockBit Ransomware v2.0 https://www.chuongdong.com/reverse%20engineering/2022/03/19/LockbitRansomware/",
    "Trend Micro LockBit Resurfaces With Version 2.0 https://trendmicro.com/en_us/research/21/h/lockbit-resurfaces-with-version-2-0-ransomware-detections-in-chi.html",
    "Calif Dissecting LockBit v3 ransomware https://calif.io/research/lockbit-v3",
]

DEFAULTS = {"n": 0x1000}     # 출처: Microsoft "first 0x1000 bytes"
ASSUMED = {"footer_size", "pad_to", "hwpx_not_large_file_extension", "small_file"}
# footer_size: 0x200 은 출처 한 건
# hwpx_not_large_file_extension: .hwpx 가 여러 청크를 암호화하는 확장자 목록에 없다고 봄
# small_file: 4 KB 보다 작은 파일은 전체가 암호화된다고 봄


def lockbit_head(size, params=None):
    """앞 n 바이트 (2.0: 4 KB)"""
    p = merge_params(DEFAULTS, params, "lockbit_head")
    if size <= 0:
        return []
    return normalize([(0, p["n"])], size)


MODES = {"lockbit_head": lockbit_head}
