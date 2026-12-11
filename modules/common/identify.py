"""
identify.py — 패밀리 판별: 피해 문서만 보고 어떤 랜섬웨어인지, 어디가 암호화됐는지 정한다

    identify(data)   피해 문서 바이트 → 판별 결과 dict. 감염되지 않은 정상 ZIP 이면 None
    describe(info)   판별 결과를 한 줄로

판별은 두 단계다.
    1) 파일 끝(푸터)의 모양으로 패밀리를 정한다
    2) 푸터에서 암호화 설정을 읽을 수 없는 패밀리는, 가능한 (패턴, 설정) 후보마다 암호화 구간을 계산해
       파일에 남은 증거와 가장 잘 맞는 것을 고른다 (footer.py 의 간격 추정과 같은 규칙)

패밀리별 푸터와 얻는 정보 (docs/pattern_spec.md 8번, 조사 문서 2차 수정본)

    패밀리        식별                                                  원본 크기          암호화 구간
    Medusa        끝 344 B, 'MEDUSA' 시그니처                          푸터에 있음        푸터의 간격
    Royal         끝 528 B, 마지막 8 B 가 -ep(1~100), 그 앞 8 B 가 크기  푸터에 있음        푸터의 -ep
    Rhysida       끝 1036 B, 길이 칸 두 개와 버전 칸(값 1)              파일 크기 - 1036   크기만으로 정해짐
    BlackCat      끝 268 B, 앞뒤 4 B 표식이 같고 그 사이 00 00 01 00    파일 크기 - 268    후보 중 증거로 고름 (추정)
    Akira         끝 534 B, 0 열두 개 + 모드(0~2) + 비율(0~100) + 원본 크기  푸터에 있음        푸터의 모드와 비율
    Play          끝 1064 B, 청크 크기 0x100000 + 표식의 xxHash32       파일 크기 - 1064   후보 중 증거로 고름 (추정)
    HYFLOCK       끝 556 B, 표식 'HFLKEY01'                             파일 크기 - 556    푸터의 암호화 길이
    Agenda 2022   끝 512 B, 표시 없음                                   파일 크기 - 512    후보 중 증거로 고름 (추정)
    LockBit 2.0   끝 512 B, 표시 없음                                   파일 크기 - 512    앞 4 KB (Agenda 2022 와 증거로 구분, 추정)
    DarkSide      끝 144 B, 표시 없음 (체크섬 계산법 미확인)            파일 크기 - 144    앞 0x80000 B (추정)
    BlackMatter   끝 132 B, 표시 없음 (체크섬 계산법 미확인)            파일 크기 - 132    앞 1 MiB (추정)

표시가 없는 푸터(512, 144, 132 B)는 '원본 끝에서 ZIP 목차가 정확히 끝나는가'로 길이를 가린다.
앞부분만 암호화하는 패밀리는 파일 끝이 평문이라 이 방법이 통한다. 전체가 암호화된 작은 파일은 가릴 수 없어 '미상'이 된다.
    Agenda 2026   끝 30 B 가 '-----END CIPHERTEXT BLOCK-----'           알 수 없음         규칙 미확인 (판별만)

판별 결과 dict
    family          "medusa" / "royal" / "rhysida" / "blackcat" / "agenda" / "akira" / "play" /
                    "hyflock" / "lockbit" / "darkside" / "blackmatter" / "unknown"
    variant         같은 패밀리 안의 구분 (예: "2022", "2026"). 없으면 ""
    confidence      "확정" (푸터 모양으로 확인) / "추정" (증거로 고름) / "미상"
    pattern, params 암호화 구간을 계산한 패턴 함수 이름과 설정 (modules/patterns)
    mode            사람이 읽는 모드 이름 (예: "Auto", "-ep 50")
    original_size   원본 크기. 모르면 None
    content_end     문서 내용이 끝나는 위치 (= 푸터 시작)
    footer_size     푸터 길이. 모르면 None
    ranges          암호화된 구간 목록. 구간을 알 수 없으면 None (그때는 CRC 가 맞는 엔트리만 건진다)
    full            전체가 암호화되어 건질 것이 없는가
    candidates      증거로 고른 경우: [{"mode", "pattern", "params", "contradictions", "unexplained", "same_as"}]
    tied            증거로 가르지 못한 다른 후보의 모드 이름들. 있으면 ranges 는 그 후보들과의 합집합이다
    evidence        증거로 쓴 엔트리 수 (증거로 고른 경우)
    note            한계나 주의할 점
  Medusa 는 여기에 footer.locate 의 값(interval, table_interval, footer_interval, interval_source, estimation)이 더 붙는다.

혼자 실행하면 파일 하나의 판별 결과를 보여 준다:
    python modules/common/identify.py <파일>
"""
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))                    # 같은 폴더의 footer, hwpx_core
sys.path.insert(0, str(HERE.parent))             # modules/patterns
import footer as medusa_footer                   # noqa: E402
from footer import collect_evidence, score_ranges   # noqa: E402
from hwpx_core import LOCAL_SIG, overlaps        # noqa: E402
from patterns import get_pattern, module_of      # noqa: E402

MIB = 1024 * 1024
EOCD_SIG = b"PK\x05\x06"                         # ZIP 목차 끝 표시 (정상 ZIP 의 맨 끝 22 B 에 있다)
EOCD_SIZE = 22

ROYAL_FOOTER = 528                               # RSA 블록 512 + 크기 8 + -ep 8
RHYSIDA_FOOTER = 0x40C                           # 키 0x200 + 길이 4 + IV 0x200 + 길이 4 + 버전 4
BLACKCAT_FOOTER = 268                            # 표식 4 + RSA 블록 256 + 00 00 01 00 + 표식 4
BLACKCAT_LENGTH = b"\x00\x00\x01\x00"            # 암호화된 키 데이터의 길이 0x100
AKIRA_FOOTER = 534                               # RSA 블록 512 + 0 채움 12 + 모드 1 + 비율 1 + 원본 크기 8
PLAY_FOOTER = 0x428                              # 표식 16 + 칸 4개 8 + 청크 크기 4 + 표식 해시 4 + 청크 수 8 + 키 1024
PLAY_CHUNK = 0x100000
AGENDA_2022_FOOTER = 512                         # RSA-4096 블록, 표시 없음
AGENDA_2026_MARK = b"-----END CIPHERTEXT BLOCK-----"

# 푸터에서 설정을 읽을 수 없는 패밀리의 후보: (모드 이름, 패턴, 설정). 앞에 있을수록 동점일 때 먼저 고른다.
# 새 관측값이 나오면 여기에 한 줄 추가하면 된다.
BLACKCAT_CANDIDATES = [
    ("Auto", "blackcat_auto", {"extension": "hwpx"}),                               # 보통 Auto (Varonis)
    ("SmartPattern [10485760, 10]", "blackcat_smartpattern", {"n": 10485760, "p": 10}),   # 공개된 구성 예시
    ("SmartPattern [31457280, 10]", "blackcat_smartpattern", {"n": 31457280, "p": 10}),   # Varonis 관측값
    ("Full", "blackcat_full", None),
]
PLAY_CANDIDATES = [                              # 암호화 규칙이 자료마다 달라 둘 다 맞춰 본다
    ("청크를 하나 걸러", "play_alternate", None),                        # SentinelOne 이 샘플을 실행해 관찰한 결과
    ("첫 청크와 마지막 청크", "play_firstlast", None),                   # Chuong Dong 의 정적 분석
]
HYFLOCK_FOOTER = 556                             # 길이 8 + IV 16 + "HFLKEY01" 8 + 실행 ID 12 + RSA 블록 512
HYFLOCK_MARK = b"HFLKEY01"
LOCKBIT_CANDIDATES = [("앞 4 KB (LockBit 2.0)", "lockbit_head", None)]
DARKSIDE_CANDIDATES = [("FAST (앞 0x80000 B)", "darkside_fast", None)]
BLACKMATTER_CANDIDATES = [("앞 1 MiB", "blackmatter_head", None)]
VARIANTS = {"agenda": "2022", "lockbit": "2.0"}
AGENDA_CANDIDATES = [
    ("percent n=1 p=1 (2MiB 단위)", "agenda_percent", {"n": 1, "p": 1, "unit": 2 * MIB}),            # Trend Micro 샘플
    ("percent n=10 p=5 (1MiB 단위)", "agenda_percent",                                              # Dark Atlas 샘플
     {"n": 10, "p": 5, "unit": MIB, "overrun": 1, "gap_or_unit": True}),
]
# 표시가 없는 푸터: (푸터 길이, 그 길이를 쓰는 패밀리들의 후보). 512 B 는 Agenda 2022 와 LockBit 2.0 이 함께 쓴다.
MARKERLESS = [
    (AGENDA_2022_FOOTER, AGENDA_CANDIDATES + LOCKBIT_CANDIDATES),
    (144, DARKSIDE_CANDIDATES),
    (132, BLACKMATTER_CANDIDATES),
]


# ---------------------------------------------------------------- 1. ZIP 끝 표시
def find_eocd(data, end):
    """[0, end) 가 ZIP 이라고 볼 때 목차 끝 표시의 위치. 표시가 있고 그 뒤 길이가 end 와 딱 맞아야 인정한다."""
    pos = data.rfind(EOCD_SIG, max(0, end - 65557), end)
    while pos != -1:
        if pos + EOCD_SIZE <= end:
            comment_len = struct.unpack_from("<H", data, pos + 20)[0]
            if pos + EOCD_SIZE + comment_len == end:
                return pos
        pos = data.rfind(EOCD_SIG, max(0, end - 65557), pos)
    return None


def is_clean_zip(data):
    """첫 엔트리와 목차 끝이 모두 제자리에 있으면 감염되지 않은 파일로 본다."""
    return data[:4] == LOCAL_SIG and find_eocd(data, len(data)) is not None


# ---------------------------------------------------------------- 2. 푸터 읽기 (패밀리마다 하나)
def read_royal(data):
    """끝 528 B: RSA 블록 512, 크기 8, -ep 8. 암호화 전에 16 의 배수로 늘리므로 내용 길이는 16 의 배수다.
    크기 칸은 자료에 따라 '원본 크기' 또는 '16 의 배수로 올린 크기'라서 둘 다 받아들인다."""
    content = len(data) - ROYAL_FOOTER
    if content <= 0 or content % 16:
        return None
    size_field, percent = struct.unpack_from("<QQ", data, len(data) - 16)
    if not 1 <= percent <= 100 or not 0 <= content - size_field < 16:
        return None
    return {"original_size": size_field, "content_end": content, "percent": percent}


def read_rhysida(data):
    """끝 0x40C B: 키 0x200, 길이 4, IV 0x200, 길이 4, 버전 4(값 1)"""
    start = len(data) - RHYSIDA_FOOTER
    if start < 0:
        return None
    key_len, = struct.unpack_from("<I", data, start + 0x200)
    iv_len, version = struct.unpack_from("<II", data, start + 0x404)
    if version != 1 or key_len != iv_len or not 0 < key_len <= 0x200:
        return None
    return {"original_size": start, "content_end": start}


def read_blackcat(data):
    """끝 268 B: 표식 4, RSA 블록 256, 00 00 01 00, 같은 표식 4. 표식은 공개 키마다 다르다."""
    start = len(data) - BLACKCAT_FOOTER
    if start < 0:
        return None
    marker = data[start:start + 4]
    if marker != data[-4:] or data[-8:-4] != BLACKCAT_LENGTH or marker in (b"\x00" * 4, b"\xff" * 4):
        return None
    return {"original_size": start, "content_end": start, "marker": marker.hex(" ")}


def read_akira(data):
    """끝 534 B: RSA 블록 512, 0 채움 12, 모드 1 (0 전체, 1 앞부분, 2 분산), 비율 1, 원본 크기 8"""
    start = len(data) - AKIRA_FOOTER
    if start <= 0 or data[start + 512:start + 524] != bytes(12):
        return None
    mode, percent = data[start + 524], data[start + 525]
    size, = struct.unpack_from("<Q", data, start + 526)
    if mode > 2 or percent > 100 or size != start:
        return None
    return {"original_size": size, "content_end": start, "enc_mode": mode, "percent": percent}


def xxhash32(data, seed=0):
    """xxHash32 (Play 푸터의 뒤쪽 표식 = 앞쪽 표식 16 B 의 xxHash32)"""
    p1, p2, p3, p4, p5 = 2654435761, 2246822519, 3266489917, 668265263, 374761393
    mask = 0xFFFFFFFF

    def rotl(x, r):
        return ((x << r) | (x >> (32 - r))) & mask

    n, i = len(data), 0
    if n >= 16:
        v = [(seed + p1 + p2) & mask, (seed + p2) & mask, seed & mask, (seed - p1) & mask]
        while i <= n - 16:
            for k in range(4):
                word = int.from_bytes(data[i:i + 4], "little")
                v[k] = (rotl((v[k] + word * p2) & mask, 13) * p1) & mask
                i += 4
        h = (rotl(v[0], 1) + rotl(v[1], 7) + rotl(v[2], 12) + rotl(v[3], 18)) & mask
    else:
        h = (seed + p5) & mask
    h = (h + n) & mask
    while i <= n - 4:
        h = (rotl((h + int.from_bytes(data[i:i + 4], "little") * p3) & mask, 17) * p4) & mask
        i += 4
    while i < n:
        h = (rotl((h + data[i] * p5) & mask, 11) * p1) & mask
        i += 1
    h ^= h >> 15
    h = (h * p2) & mask
    h ^= h >> 13
    h = (h * p3) & mask
    return h ^ (h >> 16)


def read_play(data):
    """끝 0x428 B: 표식 16, 칸 4개(각 2), 청크 크기 4, 표식의 xxHash32 4, 청크 수 8, 암호화된 키 1024.
    청크 크기가 0x100000 이어야 한다. 표식 해시까지 맞으면 '확정', 해시가 다르면 '추정'으로 둔다."""
    start = len(data) - PLAY_FOOTER
    if start <= 0:
        return None
    chunk, tail = struct.unpack_from("<II", data, start + 24)
    flags = struct.unpack_from("<HH", data, start + 20)
    if chunk != PLAY_CHUNK or any(flag > 1 for flag in flags):
        return None
    return {"original_size": start, "content_end": start,
            "marker_ok": tail == xxhash32(data[start:start + 16])}


def read_hyflock(data):
    """끝 556 B: 암호화된 앞부분 길이 8, IV 16, 표식 "HFLKEY01" 8, 실행 ID 12, RSA 블록 512"""
    start = len(data) - HYFLOCK_FOOTER
    if start <= 0 or data[start + 24:start + 32] != HYFLOCK_MARK:
        return None
    little, = struct.unpack_from("<Q", data, start)
    big, = struct.unpack_from(">Q", data, start)
    length = little if 0 < little <= start else big if 0 < big <= start else None   # 바이트 순서를 몰라 둘 다 본다
    return {"original_size": start, "content_end": start, "encrypted_length": length}


# ---------------------------------------------------------------- 3. 후보 고르기
def choose(data, original_size, content_end, candidates):
    """후보마다 암호화 구간을 계산해 증거와 맞춰 본다.

    footer.py 의 규칙 (가)~(마)에 하나를 더한다.
      (바) 목차 끝 표시(PK 05 06)가 원본 끝에 보이면 그 자리는 평문이다 → 암호화 구간이라고 하면 '모순'
           보이지 않는데 그 자리가 평문이라고 하면 → '설명 안 됨'
    반환: (고른 후보의 번호, 후보별 결과 목록, 증거 엔트리 수)
    """
    evidence = collect_evidence(data, content_end)
    eocd = find_eocd(data, original_size)
    results, seen = [], {}
    for mode, pattern, params in candidates:
        ranges = get_pattern(pattern)(original_size, params)
        contradictions, unexplained = score_ranges(evidence, ranges)
        if eocd is not None and overlaps(eocd, eocd + EOCD_SIZE, ranges):
            contradictions += 1
        elif eocd is None and original_size >= EOCD_SIZE and not overlaps(original_size - EOCD_SIZE, original_size, ranges):
            unexplained += 1
        key = tuple(ranges)
        results.append({"mode": mode, "pattern": pattern, "params": params or {}, "ranges": ranges,
                        "contradictions": contradictions, "unexplained": unexplained,
                        "same_as": seen.get(key)})          # 앞의 후보와 구간이 같으면 그 후보의 모드 이름
        seen.setdefault(key, mode)
    best = min(range(len(results)), key=lambda i: (results[i]["contradictions"] * 2 + results[i]["unexplained"], i))
    return best, results, len(evidence)


def is_full(ranges, size):
    return bool(ranges) and ranges[0][0] == 0 and ranges[0][1] >= size and size > 0


def base_info(family, **values):
    info = {"family": family, "variant": "", "confidence": "확정", "pattern": None, "params": {}, "mode": "",
            "original_size": None, "content_end": None, "footer_size": None, "ranges": None, "full": False,
            "candidates": None, "evidence": None, "note": ""}
    info.update(values)
    return info


def union(range_lists, size):
    """여러 구간 목록의 합집합"""
    out = []
    for start, end in sorted(r for ranges in range_lists for r in ranges):
        end = min(end, size)
        if start >= end:
            continue
        if out and start <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return out


def from_candidates(family, data, original_size, content_end, candidates, **values):
    """후보 중 증거와 가장 잘 맞는 것을 고른다.
    점수가 같아 가르지 못한 후보가 있으면 그 후보들의 구간을 합쳐서 쓴다.
    (덜 암호화된 쪽을 잘못 고르면 암호문을 평문으로 다루게 되므로, 모를 때는 넓게 잡는다)"""
    best, results, evidence = choose(data, original_size, content_end, candidates)
    picked = results[best]
    tied = [r for r in results if r is not picked and r["same_as"] is None and r["ranges"] != picked["ranges"]
            and (r["contradictions"], r["unexplained"]) == (picked["contradictions"], picked["unexplained"])]
    ranges, mode, note = picked["ranges"], picked["mode"], ""
    if tied:
        ranges = union([picked["ranges"]] + [r["ranges"] for r in tied], original_size)
        mode = " 또는 ".join([picked["mode"]] + [r["mode"] for r in tied])
        note = "증거로 후보를 가르지 못해 후보들의 암호화 구간을 합쳐서 씀"
    info = base_info(family, confidence="추정", pattern=picked["pattern"], params=picked["params"], mode=mode,
                     original_size=original_size, content_end=content_end, ranges=ranges,
                     full=is_full(ranges, original_size), evidence=evidence, note=note,
                     candidates=[{k: v for k, v in r.items() if k != "ranges"} for r in results], **values)
    info["tied"] = [r["mode"] for r in tied]
    picked = dict(picked, ranges=ranges)
    return info, picked


# ---------------------------------------------------------------- 4. 판별
def identify(data, estimate="auto"):
    """피해 문서 → 판별 결과. 감염되지 않은 정상 ZIP 이면 None. estimate 는 Medusa 간격 추정 방식 (footer.locate)."""
    if is_clean_zip(data):
        return None

    located = medusa_footer.locate(data, estimate=estimate)
    if located is not None:
        size = located["original_size"]
        return {**base_info("medusa", pattern="medusa_interval", params={"interval": located["interval"]},
                            mode=f"I={located['interval']}", footer_size=medusa_footer.FOOTER_SIZE,
                            full=is_full(located["ranges"], size),
                            confidence="확정" if located["interval_source"] == "footer" else "추정",
                            note="" if located["interval_source"] == "footer" else "푸터의 간격이 증거와 맞지 않아 추정한 간격을 씀"),
                **located}

    if data[-len(AGENDA_2026_MARK):] == AGENDA_2026_MARK:
        return base_info("agenda", variant="2026", content_end=len(data),
                         note="2026 빌드: 조각 위치를 정하는 규칙과 푸터 길이를 확인하지 못해 구간을 계산하지 않음. "
                              "CRC 가 맞는 엔트리만 건짐")

    found = read_akira(data)
    if found:
        mode, percent = found.pop("enc_mode"), found.pop("percent")
        size = found["original_size"]
        pattern = ("akira_full", "akira_part", "akira_spot")[mode]
        params = {} if mode == 0 else {"percent": percent}
        ranges = get_pattern(pattern)(size, params)
        return base_info("akira", pattern=pattern, params=params, footer_size=AKIRA_FOOTER, ranges=ranges,
                         mode=("전체", f"앞부분 {percent}%", f"분산 {percent}%")[mode], full=is_full(ranges, size), **found)

    found = read_play(data)
    if found:
        marker_ok = found.pop("marker_ok")
        info, _ = from_candidates("play", data, found["original_size"], found["content_end"], PLAY_CANDIDATES,
                                  footer_size=PLAY_FOOTER)
        notes = ["암호화 규칙이 자료마다 달라 후보 중에서 증거로 고름", "원본 크기는 '파일 크기 - 1064' 로 가정"]
        if not marker_ok:
            notes.append("푸터의 표식 해시가 맞지 않음 (청크 크기 칸만 일치)")
        info["note"] = "; ".join(x for x in notes + [info["note"]] if x)
        return info

    found = read_hyflock(data)
    if found:
        length, size = found.pop("encrypted_length"), found["original_size"]
        if length is None:
            return base_info("hyflock", footer_size=HYFLOCK_FOOTER, mode="길이 칸 해석 실패",
                             note="트레일러의 암호화 길이가 파일 크기와 맞지 않음. CRC 가 맞는 엔트리만 건짐", **found)
        ranges = [(0, length)]
        return base_info("hyflock", pattern="hyflock_prefix", params={"n": length}, footer_size=HYFLOCK_FOOTER,
                         ranges=ranges, mode=f"앞 {length:,} B", full=is_full(ranges, size), **found)

    found = read_rhysida(data)
    if found:
        size = found["original_size"]
        ranges = get_pattern("rhysida_chunk")(size)
        return base_info("rhysida", pattern="rhysida_chunk", mode="1MiB x 최대 4구간", footer_size=RHYSIDA_FOOTER,
                         ranges=ranges, full=is_full(ranges, size), **found)

    found = read_blackcat(data)
    if found:
        marker = found.pop("marker")
        info, _ = from_candidates("blackcat", data, found["original_size"], found["content_end"], BLACKCAT_CANDIDATES,
                                  footer_size=BLACKCAT_FOOTER)
        info["marker"] = marker
        info["note"] = "; ".join(x for x in ("모드가 암호화된 JSON 안에 있어 후보 중에서 증거로 고름", info["note"]) if x)
        return info

    found = read_royal(data)
    if found:
        percent = found.pop("percent")
        content = found["content_end"]
        ranges = get_pattern("royal_partial")(content, {"percent": percent})     # 16 의 배수로 올린 크기 기준
        return base_info("royal", pattern="royal_partial", params={"percent": percent}, mode=f"-ep {percent}",
                         footer_size=ROYAL_FOOTER, ranges=ranges, full=is_full(ranges, content), **found)

    # 표시가 없는 푸터: Agenda 2022 / LockBit 2.0 (512 B), DarkSide (144 B), BlackMatter (132 B)
    if data[:4] != LOCAL_SIG:                    # 이 패밀리들은 모두 파일 맨 앞부터 암호화한다
        for footer_size, candidates in MARKERLESS:
            original_size = len(data) - footer_size
            if original_size <= 0 or find_eocd(data, original_size) is None:
                continue                         # 원본 끝에서 ZIP 목차가 끝나야 이 길이의 푸터로 본다
            info, picked = from_candidates(None, data, original_size, original_size, candidates, footer_size=footer_size)
            family = module_of(picked["pattern"]).FAMILY
            info.update(family=family, variant=VARIANTS.get(family, ""))
            # 모순이 없고, 남은 엔트리가 하나라도 있거나 가르지 못한 후보와 구간을 합쳤을 때만 받아들인다.
            # (증거가 하나도 없는데 덜 암호화된 후보 하나만 남은 경우는 믿을 근거가 없다)
            if picked["contradictions"] == 0 and (info["evidence"] or info["tied"]):
                info["note"] = "; ".join(x for x in (f"푸터에 표시가 없어 남은 구조로 추정 (끝 {footer_size} B)", info["note"]) if x)
            else:                                # 푸터 길이는 맞는데 설정을 확인할 수 없음
                families = {module_of(pattern).FAMILY for _, pattern, _ in candidates}
                only = families.pop() if len(families) == 1 else "unknown"
                info.update(family=only, variant=VARIANTS.get(only, ""), pattern=None, params={}, mode="설정 미상",
                            ranges=None, full=False, tied=[],
                            confidence="추정" if only != "unknown" else "미상",
                            note=f"원본 끝 뒤에 {footer_size} B 가 붙은 구조지만 암호화 설정을 확인하지 못함. "
                                 "CRC 가 맞는 엔트리만 건짐")
            return info

        # 파일 끝까지 암호화된 Agenda 2022: 목차는 안 보여도 후보가 증거와 모순 없이 맞으면 인정
        original_size = len(data) - AGENDA_2022_FOOTER
        if original_size > 0:
            info, picked = from_candidates("agenda", data, original_size, original_size, AGENDA_CANDIDATES,
                                           variant="2022", footer_size=AGENDA_2022_FOOTER)
            if picked["contradictions"] == 0 and info["evidence"] and not info["full"]:
                info["note"] = "; ".join(x for x in ("푸터에 표시가 없어 남은 구조로 추정", info["note"]) if x)
                return info

    return base_info("unknown", confidence="미상", content_end=len(data),
                     note="아는 푸터가 없고 정상 ZIP 도 아님 (표시가 없는 패밀리이거나 전체 암호화). CRC 가 맞는 엔트리만 건짐")


FAMILY_NAMES = {"medusa": "Medusa", "royal": "Royal", "rhysida": "Rhysida", "blackcat": "BlackCat",
                "agenda": "Agenda", "akira": "Akira", "play": "Play", "hyflock": "HYFLOCK", "lockbit": "LockBit",
                "darkside": "DarkSide", "blackmatter": "BlackMatter", "unknown": "미상"}


def describe(info):
    """판별 결과 한 줄"""
    if info is None:
        return "감염 흔적 없음 (정상 ZIP)"
    name = FAMILY_NAMES.get(info["family"], info["family"]) + (f" {info['variant']}" if info["variant"] else "")
    parts = [f"{name} ({info['confidence']})"]
    if info["mode"]:
        parts.append(f"모드 {info['mode']}")
    if info["original_size"] is not None:
        parts.append(f"원본 {info['original_size']:,} B")
    if info["ranges"] is None:
        parts.append("암호화 구간 알 수 없음")
    elif info["full"]:
        parts.append("전체 암호화 (복구 대상 아님)")
    else:
        parts.append(f"암호화 구간 {len(info['ranges'])}개, {sum(e - s for s, e in info['ranges']):,} B")
    return ", ".join(parts)


def main():
    if len(sys.argv) < 2:
        print("사용법: python modules/common/identify.py <파일>")
        return 1
    path = Path(sys.argv[1])
    data = path.read_bytes()
    info = identify(data)
    print(f"{path.name}  ({len(data):,} B)")
    print("  " + describe(info))
    if info:
        if info["note"]:
            print(f"  주의: {info['note']}")
        for c in info["candidates"] or []:
            same = f" (= {c['same_as']} 와 같은 구간)" if c["same_as"] else ""
            mark = "  ← 선택" if c["mode"] in info["mode"].split(" 또는 ") else ""
            print(f"    후보 {c['mode']:<30} 모순 {c['contradictions']:>3}, 설명 안 됨 {c['unexplained']:>3}{same}{mark}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
