"""
<패밀리>.py — <패밀리> 간헐 암호화 패턴      ← 이 파일을 복사해서 이름을 바꾼다 (예: akira.py)

규칙 (출처: 자료 이름 + 쪽/그림 번호)
    1. ...
    2. ...
자료끼리 다르면 둘 다 적고, 어느 쪽을 기본값으로 했는지 적는다.
"""
try:
    from .base import merge_params, normalize
except ImportError:
    from base import merge_params, normalize

FAMILY = "family"            # 소문자 영어
FOOTER_SIZE = 0              # 파일 끝에 붙는 바이트 수. 모르면 None + ASSUMED 에 적기
PAD_TO = 1                   # 파일이 늘어나는 단위 (늘지 않으면 1)
SOURCES = ["출처 1", "출처 2"]  # 두 개 이상

DEFAULTS = {
    "head_bytes": 0x10000,   # 출처: ... (단위는 항상 바이트)
}
ASSUMED = {"head_bytes"}     # '확인 못 함'이라 가정한 것 (설정 키 또는 규칙 이름)


def family_mode(size, params=None):
    """<패밀리> <모드>: 한 줄 설명"""
    p = merge_params(DEFAULTS, params, "family_mode")
    if size <= 0:
        return []
    return normalize([(0, p["head_bytes"])], size)


MODES = {"family_mode": family_mode}
