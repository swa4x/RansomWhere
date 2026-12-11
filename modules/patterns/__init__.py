"""
patterns — 패밀리별 간헐 암호화 패턴 함수 모음

    from patterns import get_pattern, ALL
    ranges = get_pattern("royal_partial")(size, {"percent": 30})

새 패밀리를 추가하면 아래 FAMILIES 에 모듈 하나만 넣으면 된다.
"""
try:
    from . import agenda, akira, blackcat, blackmatter, darkside, hyflock, lockbit, medusa, play, rhysida, royal
except ImportError:
    import agenda
    import akira
    import blackcat
    import blackmatter
    import darkside
    import hyflock
    import lockbit
    import medusa
    import play
    import rhysida
    import royal

FAMILIES = [medusa, royal, blackcat, agenda, rhysida, akira, play, hyflock, darkside, blackmatter, lockbit]   # ← 여기에 추가

ALL = {}
for _module in FAMILIES:
    for _name, _func in _module.MODES.items():
        if _name in ALL:
            raise RuntimeError(f"패턴 이름 중복: {_name}")
        ALL[_name] = _func


def get_pattern(name):
    try:
        return ALL[name]
    except KeyError:
        raise KeyError(f"없는 패턴 {name!r}. 가능: {sorted(ALL)}") from None


def module_of(name):
    """패턴 이름 → 그 패밀리 모듈 (FOOTER_SIZE, PAD_TO, ASSUMED, SOURCES 를 볼 때)"""
    for module in FAMILIES:
        if name in module.MODES:
            return module
    raise KeyError(name)
