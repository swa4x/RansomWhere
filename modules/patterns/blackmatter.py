"""
blackmatter.py — BlackMatter 앞부분 암호화 패턴

규칙
    파일이 1 MiB 보다 작으면 전체, 크면 첫 1 MiB 만 암호화                       (Tesorion, v1.2)
    읽는 단위 0x100000 B. 건너뛰는 크기가 0 이면 첫 0x100000 B 뒤에 멈춘다       (Chuong Dong, v2.0)
    Sophos 의 파일 동작 기록: 1 MB 를 읽고 쓴 뒤 132 B 를 파일 끝에 붙인다. Group-IB: 기본은 첫 1 메가바이트만.

    큰 파일 옵션: 확장자가 mdf, ndf, edb, mdb, accdb 인 파일은 1 MiB 를 암호화할 때마다 파일 크기에 따른 크기만큼 건너뛴다
    (Chuong Dong 의 표: 0x8000000 미만이면 0x200000 ...). HWPX 는 해당하지 않아 만들지 않았다.

푸터 132 B   (Chuong Dong v2.0: fileFooter[132], Sophos: 132-byte decryption blob)
    체크섬 4 | RSA-1024 로 암호화한 행렬 128      (순서는 분석자가 버퍼 배치에서 추정한 것)
    이미 암호화된 파일인지는 128 B 의 체크섬을 다시 계산해 비교한다. 계산법은 확인하지 못해 판별에 쓰지 않는다.
    Tesorion 의 v1.2 분석은 푸터에 원본 크기와 표식 값이 있다고 적는다 → 판마다 다를 수 있다. v2.0 기준으로 만든다.
"""
try:
    from .base import merge_params, normalize
except ImportError:
    from base import merge_params, normalize

FAMILY = "blackmatter"
FOOTER_SIZE = 132            # 4 + 128
PAD_TO = 1                   # Salsa20(초기) / ChaCha20 변형(v2.0), 스트림 암호
SOURCES = [
    "Tesorion Analysis of the BlackMatter ransomware (v1.2) https://www.tesorion.nl/en/posts/analysis-of-the-blackmatter-ransomware/",
    "Chuong Dong BlackMatter Ransomware v2.0 https://www.chuongdong.com/reverse%20engineering/2021/09/05/BlackMatterRansomware/",
    "Sophos BlackMatter ransomware emerges from the shadow of DarkSide https://www.sophos.com/en-us/blog/blackmatter-ransomware-emerges-from-the-shadow-of-darkside",
    "Group-IB BlackMatter https://www.group-ib.com/blog/blackmatter2/",
]

DEFAULTS = {"n": 0x100000}   # 출처: Tesorion "1MiB", Chuong Dong "0x100000"
ASSUMED = {"checksum", "footer_layout", "large_file_extensions"}
# checksum: 푸터 체크섬의 계산법을 확인 못 함. 시뮬레이터는 가짜 값을 넣는다
# footer_layout: 132 B 안의 순서는 추정, 판(v1.2 / v2.0)에 따라 다를 수 있음
# large_file_extensions: 큰 파일 옵션은 만들지 않음


def blackmatter_head(size, params=None):
    """앞 n 바이트 (n 보다 작은 파일은 전체)"""
    p = merge_params(DEFAULTS, params, "blackmatter_head")
    if size <= 0:
        return []
    return normalize([(0, p["n"])], size)


MODES = {"blackmatter_head": blackmatter_head}
