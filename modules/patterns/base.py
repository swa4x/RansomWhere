"""
base.py — 패턴 함수가 함께 쓰는 검사와 도우미 (팀 공통, 고치기 전에 김지민에게 말하기)

패턴 함수의 모양 (docs/pattern_spec.md 참고)

    def <패밀리>_<모드>(size: int, params: dict | None = None) -> list[tuple[int, int]]

    size     원본 파일 크기 (바이트)
    params   설정값. None 이면 기본값. 모르는 키를 넣으면 ValueError
    반환     원본 파일 기준 암호화 구간 [(시작, 끝), ...]
             끝은 포함하지 않음, 시작 순 정렬, 겹침·맞닿음 없음, 0 <= 시작 < 끝 <= size

이 형식은 m2 detector 의 classify(entry, ranges) 와 m4 ceiling 이 이미 쓰는 ranges 와 같다.
"""

Ranges = list  # list[tuple[int, int]]


def merge_params(defaults, params, name="pattern"):
    """기본값 위에 params 를 덮어쓴다. 기본값에 없는 키는 오타로 보고 막는다."""
    params = dict(params or {})
    unknown = set(params) - set(defaults)
    if unknown:
        raise ValueError(f"{name}: 모르는 설정 {sorted(unknown)} (가능: {sorted(defaults)})")
    return {**defaults, **params}


def normalize(ranges, size):
    """구간을 파일 안으로 자르고, 정렬하고, 겹치거나 맞닿은 것은 합친다. 빈 구간은 버린다."""
    clipped = sorted((max(0, int(s)), min(size, int(e))) for s, e in ranges)
    out = []
    for start, end in clipped:
        if start >= end:
            continue
        if out and start <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return out


def validate(ranges, size):
    """패턴 함수의 반환값이 약속을 지키는지 검사한다. 어기면 AssertionError (테스트에서 쓴다)."""
    assert isinstance(ranges, list), f"list 여야 함: {type(ranges).__name__}"
    prev_end = -1
    for item in ranges:
        assert isinstance(item, tuple) and len(item) == 2, f"(시작, 끝) 튜플이어야 함: {item!r}"
        start, end = item
        assert isinstance(start, int) and isinstance(end, int), f"정수(바이트)여야 함: {item!r}"
        assert 0 <= start < end <= size, f"0 <= 시작 < 끝 <= size({size}) 위반: {item!r}"
        assert start > prev_end, f"정렬되지 않았거나 겹치거나 맞닿음 (normalize 로 합치기): {item!r}"
        prev_end = end
    return True


def encrypted_bytes(ranges):
    return sum(end - start for start, end in ranges)


def round_down(value, unit):
    return value // unit * unit


def round_up(value, unit):
    return -(-value // unit) * unit
