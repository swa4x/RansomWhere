"""
evaluate_family_deflate.py — 패밀리별 DEFLATE 부분 복구 적용 가능성과 성능 (M4)

질문: 손상 구간 뒤 DEFLATE 재동기화(m3_recovery/deflate_resync.py)가 Medusa 밖의 패밀리에서도 쓸모가 있는가?

방법 (패밀리마다 같은 절차, 같은 공통 모듈)
    1. 손상 구간  팀의 패턴 함수(modules/patterns)가 계산한다. 설정은 simulator.RUNS / identify 후보 /
                  ceiling_compare 와 같은 값이고 바꾸지 않는다.
    2. 구조 분류  원본의 본문 section 엔트리 위치와 손상 구간을 겹쳐 A~G 로 나눈다 (아래 '분류').
    3. 무해 재현  원본 사본(메모리)의 손상 구간을 0xA5 로 덮어쓴다. 암호화하지 않는다. 파일로 저장하지 않는다.
                  푸터와 패딩은 붙이지 않는다. 그래서 '검증용 피해 파일'이 아니라 '손상 구간 재현'이다.
    4. 복구       Baseline  : 팀 extractor.extract (판정 모듈에 3의 손상 구간을 그대로 알려 줌)
                  Proposed A: Baseline + 재동기화로 확정된 hp:t 요소
                  Proposed B: A + 확정 문자 조각
                  복구 함수에는 손상본 바이트와 손상 구간만 준다. 원본은 2(분류)와 채점에만 쓴다.
    --victims 를 주면 실제 검증용 피해 파일(dataset/sim_medusa_v4 형식)을 팀 판별 모듈(identify)까지 포함해 돌린다.

분류 (본문 section 엔트리 1개 = 정확히 1개 분류, 위에서부터 먼저 맞는 것)
    A  손상 없음            로컬 헤더와 압축 데이터가 손상 구간과 겹치지 않음
    B  본문 전체 손상       압축 데이터 전부가 손상 구간 안 (헤더 손상 여부와 무관)
    C  로컬 헤더 손상       헤더가 손상 구간에 걸림 (데이터 일부는 남아 있음)
    D  필수 압축 정보 손상  헤더는 무사, 첫 블록의 머리(허프만 표)가 손상 구간에 걸림
    E  뒷부분만 손상        헤더·표 무사, 첫 손상 구간부터 엔트리 끝까지 남은 평문이 없음
    F  중간 손상 1곳        헤더·표 무사, 손상 구간 1개, 그 뒤에 평문 압축 데이터가 남음
    G  여러 곳 손상         헤더·표 무사, 손상 구간 2개 이상, 첫 손상 뒤에 평문 압축 데이터가 남음
    겹치는 경우(예: 헤더도 걸리고 데이터도 전부 걸림)는 위 순서로 한 번만 센다. F·G 만 재동기화 적용 조건을
    구조상 충족한다. 구조상 충족해도 실제로 되는지는 4의 실행 결과(segments)로 따로 확인한다.

지표 (서로 섞지 않는다)
    team_rate     팀 evaluate.py 의 본문 복원율: section 별 문단 텍스트를 '앞에서부터' 비교. 손상 뒤 텍스트는
                  정의상 셀 수 없으므로 Baseline 값만 낸다.
    elem_*        hp:t 요소 단위 LCS 복구율 (DEFLATE_PARTIAL_RECOVERY_REPORT 의 '요소 단위'). Baseline / A
    frag_any      조각이 원본 hp:t 요소의 부분 문자열이면 인정 (반복 문구가 있으면 과대평가 가능)
    frag_ordered  조각을 스트림 순서대로, Baseline 이 건진 부분 뒤에서, 겹치지 않게 한 번씩만 대응 (엄격)
    B 복구율 = (A 의 일치 글자 + 조각 글자) / 원본 글자. any 기준과 ordered 기준을 따로 낸다.

실행 (프로젝트 루트에서)
    python3 modules/m4_evaluation/evaluate_family_deflate.py --originals <원본 폴더> [--run 이름,...] [--jobs 4]
    python3 modules/m4_evaluation/evaluate_family_deflate.py --originals <원본 폴더> --victims <sim_medusa_v4 폴더>
출력: results/evaluation/family_deflate/docs_<run>.csv, entries_<run>.csv  (요약은 summarize_family_deflate.py)
"""
import argparse
import csv
import hashlib
import html
import json
import re
import struct
import sys
import time
import zipfile
from collections import Counter
from difflib import SequenceMatcher
from multiprocessing import Pool
from pathlib import Path
from xml.etree import ElementTree
from xml.parsers import expat

ROOT = Path(__file__).resolve().parents[2]
for folder in ("common", "m2_detector", "m3_recovery", "m4_evaluation"):
    sys.path.insert(0, str(ROOT / "modules" / folder))
sys.path.insert(0, str(ROOT / "modules"))
import detector                                                   # noqa: E402  팀 판정 모듈
from extractor import extract, section_text                       # noqa: E402  팀 추출 모듈 (Baseline)
from evaluate import common_prefix_length                         # noqa: E402  팀 채점 함수
from patterns import get_pattern                                  # noqa: E402  팀 패턴 함수
import deflate_resync as D                                        # noqa: E402  공통 재동기화 모듈

MIB = 1024 * 1024
FILL = 0xA5
SECTION = D.SECTION_RE
OUT_DIR = ROOT / "results" / "evaluation" / "family_deflate"
REAL_IDENTIFY = detector.identify

# (실행 이름, 표시 이름, 패턴, 설정, 설정의 출처)  — 팀 시뮬레이터의 RUNS 를 그대로 읽는다. 여기서 설정을 정하지 않는다.
sys.path.insert(0, str(ROOT / "modules" / "m1_simulator"))
import simulator as _simulator                                    # noqa: E402  팀 실행 목록
RUNS = [(name, f"{family} · {name}", pattern, params, f"simulator.RUNS {name}")
        for name, family, pattern, params in _simulator.RUNS]
AKIRA_RUNS = tuple(name for name, family, pattern, _ in _simulator.RUNS if pattern == "akira_auto")
AKIRA_SMALL_LIMIT = 2_000_000

CAUSE_OK = "본문이 이미 정상적으로 복구됨"
CAUSE = {"A": CAUSE_OK, "B": "본문 전체 손상", "C": "로컬 헤더 손상", "D": "필수 압축 정보 손상",
         "E": "손상 이후 정상 데이터 없음"}
CAUSE_SYNC, CAUSE_NONE = "재동기화 실패", "완전한 XML 요소 추출 실패 (조각도 없음)"
CAUSE_FRAG, CAUSE_GAIN = "문자 조각만 추출 가능", "추가 요소 확보 (성공)"
CAUSE_ORDER = [CAUSE_GAIN, CAUSE_FRAG, CAUSE_NONE, CAUSE_SYNC, CAUSE["E"], CAUSE["D"], CAUSE["C"], CAUSE["B"], CAUSE_OK]

DOC_FIELDS = [
    "run", "label", "source", "file", "size", "size_group", "akira_mode", "full_encrypted", "encrypted_bytes",
    "ranges", "range_min", "range_max", "sections", "A", "B", "C", "D", "E", "F", "G", "later_header_sections",
    "body_damaged", "structurally_applicable", "actually_applied",
    "truth_chars_team", "team_matched", "team_rate",
    "truth_chars", "base_chars", "base_matched", "base_rate", "a_chars", "a_matched", "a_rate",
    "added_elements", "added_chars", "added_matched",
    "frag_count", "frag_chars", "frag_any", "frag_ordered", "frag_other_xml", "frag_wrong", "frag_short_any",
    "b_rate_any", "b_rate_ordered",
    "base_not_in_truth", "a_not_in_truth",
    "segments_inblock", "segments_header", "segments_anchored", "output_bytes", "known_bytes", "known_mismatch",
    "wrong_sync", "base_ms", "resync_ms", "cause", "error",
]
ENTRY_FIELDS = ["run", "file", "size_group", "entry", "compressed_size", "original_size", "blocks", "class",
                "holes", "hole_bytes", "plain_after_first_hole", "end_intact", "later_header_in_plain",
                "segments", "added_elements", "frag_chars_any", "output_bytes", "known_bytes", "cause"]


# ---------------------------------------------------------------- 원본 구조 (분류와 채점에만 사용)
def truth_elements(xml):
    root = ElementTree.fromstring(xml)
    return [t for t in ("".join(el.itertext()) for el in root.iter() if el.tag.endswith("}t")) if t]


def prefix_elements(xml):
    """앞부분만 남은 XML 에서 완전히 닫힌 hp:t 요소의 텍스트 (recover_partial.partial_text_elements 와 같은 방식)."""
    try:
        xml.decode("utf-8")
    except UnicodeDecodeError as error:
        xml = xml[:error.start]
    texts, buffer, depth = [], [], [0]

    def start(name, attrs):
        if depth[0]:
            depth[0] += 1
        elif name == "t" or name.endswith(":t"):
            depth[0] = 1
            buffer.clear()

    def end(name):
        if depth[0]:
            depth[0] -= 1
            if depth[0] == 0 and buffer:
                texts.append("".join(buffer))

    def chars(text):
        if depth[0]:
            buffer.append(text)

    parser = expat.ParserCreate()
    parser.StartElementHandler, parser.EndElementHandler, parser.CharacterDataHandler = start, end, chars
    try:
        parser.Parse(xml, True)
    except expat.ExpatError:
        pass
    return [t for t in texts if t]


def block_layout(compressed):
    """(첫 블록 머리가 끝나는 바이트 위치, 블록 시작 비트 목록). 원본 압축 스트림을 처음부터 따라간다."""
    buf = compressed + bytes(16)
    end_bit = len(compressed) * 8
    out, known = bytearray(D.WINDOW), bytearray(D.WINDOW)
    pos, starts, head_end = 0, [], None
    while True:
        status, block = D.parse_block_header(buf, pos, end_bit)
        if status != "ok":
            break
        starts.append(pos)
        if head_end is None:
            head_end = (block["body"] + 7) // 8
        if block["kind"] == 0:
            pos = block["body"] + block["length"] * 8
        else:
            pos, status = D._inflate_block(buf, block["body"], end_bit, block["tables"], out, known, 1 << 30)
            if status != "eob":
                break
            del out[:-D.WINDOW], known[:-D.WINDOW]
        if block["bfinal"]:
            break
    return head_end or 1, starts


def load_structure(path, cache_dir):
    """원본 1개의 본문 section 구조와 정답 텍스트. 느린 부분(블록 경계)은 캐시한다."""
    raw = path.read_bytes()
    cache = cache_dir / (hashlib.sha256(raw).hexdigest()[:24] + ".json") if cache_dir else None
    layout = json.loads(cache.read_text(encoding="utf-8")) if cache and cache.is_file() else None
    sections = []
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            if not SECTION.match(info.filename):
                continue
            name_len, extra_len = struct.unpack_from("<HH", raw, info.header_offset + 26)
            data_offset = info.header_offset + 30 + name_len + extra_len
            xml = archive.read(info)
            sections.append({"name": info.filename, "header_offset": info.header_offset, "data_offset": data_offset,
                             "compressed_size": info.compress_size, "original_size": info.file_size,
                             "method": info.compress_type, "xml": xml})
    sections.sort(key=lambda s: int(SECTION.match(s["name"]).group(1)))
    if layout is None:
        layout = {}
        for s in sections:
            comp = raw[s["data_offset"]:s["data_offset"] + s["compressed_size"]]
            layout[s["name"]] = block_layout(comp) if s["method"] == 8 else (1, [0])
        if cache:
            cache.write_text(json.dumps(layout), encoding="utf-8")
    for s in sections:
        s["head_end"], s["block_starts"] = layout[s["name"]]
    return raw, sections


def classify_section(section, ranges):
    """A~G 분류와 근거 수치 (모듈 docstring 의 '분류')."""
    h, d, c = section["header_offset"], section["data_offset"], section["compressed_size"]
    holes = sorted((max(s, d) - d, min(e, d + c) - d) for s, e in ranges if s < d + c and e > d)
    merged = []
    for s, e in holes:
        if merged and s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    hole_bytes = sum(e - s for s, e in merged)
    header_hit = any(s < d and e > h for s, e in ranges)
    info = {"holes": len(merged), "hole_bytes": hole_bytes, "plain_after": 0, "end_intact": 0, "later_header": 0}
    if merged:
        info["plain_after"] = (c - merged[0][0]) - hole_bytes
        info["end_intact"] = int(merged[-1][1] < c)

    def in_hole(byte):
        return any(s <= byte < e for s, e in merged)
    # 첫 블록 뒤의 블록 머리가 평문 구간에 온전히 있는가 (머리 길이를 넉넉히 256 B 로 봄)
    info["later_header"] = int(any(not in_hole(b // 8) and not in_hole(min(b // 8 + 256, c - 1))
                                   for b in section["block_starts"][1:]))
    if not merged and not header_hit:
        cls = "A"
    elif hole_bytes >= c:
        cls = "B"
    elif header_hit:
        cls = "C"
    elif merged[0][0] < section["head_end"]:
        cls = "D"
    elif info["plain_after"] <= 0:
        cls = "E"
    elif len(merged) == 1:
        cls = "F"
    else:
        cls = "G"
    return cls, info


# ---------------------------------------------------------------- 채점 도우미
LCS_WORK_LIMIT = 20_000_000


def aligned_chars(found, truth):
    """순서를 지켜 원본과 일치한 글자 수 (HWPX-Recovery evaluate_recovery.aligned_chars 와 같은 계산)."""
    head, limit = 0, min(len(found), len(truth))
    while head < limit and found[head] == truth[head]:
        head += 1
    tail = 0
    while tail < limit - head and found[len(found) - 1 - tail] == truth[len(truth) - 1 - tail]:
        tail += 1
    matched = sum(len(t) for t in truth[:head]) + sum(len(t) for t in truth[len(truth) - tail:])
    mid_truth, mid_found = truth[head:len(truth) - tail], found[head:len(found) - tail]
    if not mid_truth or not mid_found or len(mid_truth) * len(mid_found) > LCS_WORK_LIMIT:
        return matched
    blocks = SequenceMatcher(None, mid_truth, mid_found, autojunk=False).get_matching_blocks()
    return matched + sum(len(t) for block in blocks for t in mid_truth[block.a:block.a + block.size])


def true_positions(compressed, start_bits):
    """원본 압축 스트림에서 각 start_bit 가 진짜 토큰 경계인지와 그때의 출력 위치 (채점 전용)."""
    buf = compressed + bytes(16)
    out, known = bytearray(D.WINDOW), bytearray(D.WINDOW)
    pos, block, result = 0, None, []
    for target in start_bits:
        status, pos, block, _ = D.decode_from(buf, pos, target, block, out, known, D.MAX_OUTPUT)
        if status != "truncated":
            result.extend([None] * (len(start_bits) - len(result)))
            break
        result.append(len(out) - D.WINDOW if pos == target else None)
    return result


def ratio(a, b):
    return round(a / b, 4) if b else ""


# ---------------------------------------------------------------- 문서 1개
def evaluate_document(task):
    run, label, source, original_path, victim_path, ranges, cache_dir = task
    original_path = Path(original_path)
    row = dict.fromkeys(DOC_FIELDS, "")
    row.update(run=run, label=label, source=source, file=original_path.name)
    entries = []
    try:
        raw, sections = load_structure(original_path, Path(cache_dir) if cache_dir else None)
        size = len(raw)
        ranges = [tuple(r) for r in ranges]
        group = "1MiB 미만" if size < MIB else "1MiB 이상"
        covered = sum(e - s for s, e in ranges)
        row.update(size=size, size_group=group, encrypted_bytes=covered, ranges=len(ranges),
                   full_encrypted=int(covered >= size),
                   range_min=min((e - s for s, e in ranges), default=0),
                   range_max=max((e - s for s, e in ranges), default=0),
                   akira_mode=("small" if size <= AKIRA_SMALL_LIMIT else "large") if run == "akira_auto" else "")

        # 2. 구조 분류 (원본 + 손상 구간)
        classes = {}
        for section in sections:
            classes[section["name"]] = classify_section(section, ranges)
        counts = Counter(cls for cls, _ in classes.values())
        row.update(sections=len(sections), **{k: counts.get(k, 0) for k in "ABCDEFG"},
                   later_header_sections=sum(info["later_header"] for cls, info in classes.values() if cls in "CD"),
                   body_damaged=int(any(cls != "A" for cls, _ in classes.values())),
                   structurally_applicable=int(any(cls in "FG" for cls, _ in classes.values())))

        # 3. 손상본 준비
        if victim_path:                                            # 실제 검증용 피해 파일 + 팀 판별
            damaged = Path(victim_path).read_bytes()
            detector.identify = REAL_IDENTIFY
            given = None
        else:                                                      # 무해 재현: 손상 구간을 0xA5 로 덮어씀
            buffer = bytearray(raw)
            for s, e in ranges:
                buffer[s:e] = bytes([FILL]) * (e - s)
            damaged = bytes(buffer)
            info = {"family": run, "ranges": list(ranges), "content_end": len(damaged), "mode": label, "note": ""}
            detector.identify = lambda data, _info=info: _info     # 판정 모듈에 손상 구간만 알려 준다
            given = list(ranges)

        # 4. 복구 (손상본과 손상 구간만 사용)
        t0 = time.perf_counter()
        base = extract(damaged)
        t1 = time.perf_counter()
        result = D.extract_resync(damaged, damage_ranges=given, keep_bytes=True)
        t2 = time.perf_counter()
        row.update(base_ms=round((t1 - t0) * 1000, 2), resync_ms=round((t2 - t1) * 1000, 2))

        # 채점 (여기부터 원본 사용)
        items = {item["name"]: item for item in base["items"]}
        reports = {report["name"]: report for report in result["resync_report"]}
        team_truth = team_match = 0
        truth_all, base_all, a_all = [], [], []
        frag = Counter()
        seg_counts = Counter()
        for section in sections:
            name, xml = section["name"], section["xml"]
            truth = truth_elements(xml)
            truth_paragraphs = "\n".join(section_text(xml))
            team_truth += len(truth_paragraphs)
            item = items.get(name)
            base_elements = []
            if item is not None:
                team_match += common_prefix_length("\n".join(section_text(item["payload"])), truth_paragraphs)
                base_elements = truth_elements(item["payload"]) if item["status"] == "complete" \
                    else prefix_elements(item["payload"])
            added = result["resync_elements"].get(name, [])
            fragments = result["resync_fragments"].get(name, [])
            truth_all += truth
            base_all += base_elements
            a_all += base_elements + added

            joined = "\x00".join(truth)
            lead = 0
            while lead < min(len(base_elements), len(truth)) and base_elements[lead] == truth[lead]:
                lead += 1
            cursor = len("\x00".join(truth[:lead]))                # Baseline 이 건진 부분 뒤에서만 대응
            entry_any = 0
            for text in fragments:
                frag["count"] += 1
                frag["chars"] += len(text)
                if text in joined:
                    frag["any"] += len(text)
                    entry_any += len(text)
                    if len(text) < 8:
                        frag["short_any"] += len(text)
                    at = joined.find(text, cursor)
                    if at >= 0:
                        frag["ordered"] += len(text)
                        cursor = at + len(text)
                elif text.encode() in xml or html.escape(text, quote=False).encode() in xml:
                    frag["other_xml"] += len(text)
                else:
                    frag["wrong"] += len(text)

            report = reports.get(name, {"segments": []})
            segs = [seg for seg in report["segments"] if seg["kind"] != "prefix"]
            compressed = raw[section["data_offset"]:section["data_offset"] + section["compressed_size"]]
            places = true_positions(compressed, [seg["start_bit"] for seg in segs]) if segs else []
            out_bytes = known_bytes = 0
            for seg, at in zip(segs, places):
                seg_counts[seg["kind"]] += 1
                seg_counts["anchored"] += seg["position"] is not None
                out_bytes += seg["output_bytes"]
                known_bytes += seg["known_bytes"]
                if at is None:
                    seg_counts["wrong_sync"] += 1
                    continue
                if seg["position"] is not None and seg["position"] != at:
                    seg_counts["mismatch"] += seg["known_bytes"]
                    continue
                ref = xml[at:at + len(seg["out"])]
                seg_counts["mismatch"] += abs(len(ref) - len(seg["out"]))
                seg_counts["mismatch"] += sum(1 for o, k, r in zip(seg["out"], seg["known"], ref) if k and o != r)
            seg_counts["out"] += out_bytes
            seg_counts["known"] += known_bytes

            cls, info = classes[name]
            if segs:
                cause = CAUSE_GAIN if added else CAUSE_FRAG if entry_any else CAUSE_NONE
            elif cls in "FG":
                cause = CAUSE_SYNC
            else:
                cause = CAUSE[cls]
            entries.append({"run": run, "file": original_path.name, "size_group": group, "entry": name,
                            "compressed_size": section["compressed_size"], "original_size": section["original_size"],
                            "blocks": len(section["block_starts"]), "class": cls, "holes": info["holes"],
                            "hole_bytes": info["hole_bytes"], "plain_after_first_hole": info["plain_after"],
                            "end_intact": info["end_intact"], "later_header_in_plain": info["later_header"],
                            "segments": len(segs), "added_elements": len(added), "frag_chars_any": entry_any,
                            "output_bytes": out_bytes, "known_bytes": known_bytes, "cause": cause})

        truth_chars = sum(len(t) for t in truth_all)
        base_chars, a_chars = sum(len(t) for t in base_all), sum(len(t) for t in a_all)
        base_matched = aligned_chars(base_all, truth_all) if truth_chars else 0
        a_matched = aligned_chars(a_all, truth_all) if truth_chars else 0
        a_matched = max(a_matched, base_matched)                   # 정렬 근사 때문에 줄어든 것처럼 보이는 경우 방지
        row.update(
            actually_applied=int(seg_counts["inblock"] + seg_counts["header"] > 0),
            truth_chars_team=team_truth, team_matched=team_match, team_rate=ratio(team_match, team_truth),
            truth_chars=truth_chars, base_chars=base_chars, base_matched=base_matched,
            base_rate=ratio(base_matched, truth_chars), a_chars=a_chars, a_matched=a_matched,
            a_rate=ratio(a_matched, truth_chars),
            added_elements=sum(len(v) for v in result["resync_elements"].values()),
            added_chars=a_chars - base_chars, added_matched=a_matched - base_matched,
            frag_count=frag["count"], frag_chars=frag["chars"], frag_any=frag["any"], frag_ordered=frag["ordered"],
            frag_other_xml=frag["other_xml"], frag_wrong=frag["wrong"], frag_short_any=frag["short_any"],
            b_rate_any=ratio(min(a_matched + frag["any"], truth_chars), truth_chars),
            b_rate_ordered=ratio(min(a_matched + frag["ordered"], truth_chars), truth_chars),
            base_not_in_truth=sum((Counter(base_all) - Counter(truth_all)).values()),
            a_not_in_truth=sum((Counter(a_all) - Counter(truth_all)).values()),
            segments_inblock=seg_counts["inblock"], segments_header=seg_counts["header"],
            segments_anchored=seg_counts["anchored"], output_bytes=seg_counts["out"], known_bytes=seg_counts["known"],
            known_mismatch=seg_counts["mismatch"], wrong_sync=seg_counts["wrong_sync"],
            cause=min((e["cause"] for e in entries), key=CAUSE_ORDER.index) if entries else "본문 section 없음",
        )
    except Exception as error:                                     # 문서 하나의 오류는 기록하고 계속
        row["error"] = f"{type(error).__name__}: {error}"
    finally:
        detector.identify = REAL_IDENTIFY
    return row, entries


def write_csv(path, fields, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def run_tasks(name, tasks, jobs):
    rows, entries = [], []
    with Pool(jobs) as pool:
        for row, part in pool.imap_unordered(evaluate_document, tasks, chunksize=1):
            rows.append(row)
            entries += part
    rows.sort(key=lambda r: r["file"])
    entries.sort(key=lambda e: (e["file"], e["entry"]))
    write_csv(OUT_DIR / f"docs_{name}.csv", DOC_FIELDS, rows)
    write_csv(OUT_DIR / f"entries_{name}.csv", ENTRY_FIELDS, entries)
    errors = [r for r in rows if r["error"]]
    applied = sum(1 for r in rows if r["actually_applied"] == 1)
    print(f"[{name}] 문서 {len(rows)}개, 오류 {len(errors)}개, 본문 손상 {sum(1 for r in rows if r['body_damaged'] == 1)}개, "
          f"재동기화 실제 적용 {applied}개", flush=True)
    for r in errors[:3]:
        print("   ", r["file"], r["error"])


def main():
    parser = argparse.ArgumentParser(description="패밀리별 DEFLATE 부분 복구 적용 가능성·성능 평가")
    parser.add_argument("--originals", default=str(ROOT / "dataset" / "originals"))
    parser.add_argument("--run", default=None, help="실행 이름(쉼표 구분). 생략하면 전부")
    parser.add_argument("--victims", default=None, help="실제 검증용 피해 파일 폴더 (labels/*.json 포함)")
    parser.add_argument("--cache-dir", default=None, help="원본 블록 구조 캐시 폴더")
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    originals = sorted(Path(args.originals).glob("*.hwpx"))
    if not originals:
        print(f"원본이 없습니다: {args.originals}")
        return 1
    if args.cache_dir:
        Path(args.cache_dir).mkdir(parents=True, exist_ok=True)

    if args.victims:
        by_sha = {hashlib.sha256(p.read_bytes()).hexdigest(): p for p in originals}
        by_name = {p.name: p for p in originals}
        tasks = []
        for victim in sorted(Path(args.victims).glob("*.hwpx")):
            label_path = Path(args.victims) / "labels" / f"{victim.stem}.json"
            if not label_path.is_file():
                continue
            meta = json.loads(label_path.read_text(encoding="utf-8"))
            source = by_sha.get(meta.get("source_sha256") or meta.get("original_sha256")) or by_name.get(meta.get("original_file", ""))
            if source is not None:
                tasks.append(("medusa_victims", "Medusa (검증용 피해 파일)", "검증용 피해 파일 + 팀 판별(identify)",
                              str(source), str(victim), meta["encrypted_ranges"], args.cache_dir))
        run_tasks("medusa_victims", tasks, args.jobs)
        return 0

    wanted = set(args.run.split(",")) if args.run else None
    for name, label, pattern, params, origin in RUNS:
        if wanted and name not in wanted:
            continue
        function = get_pattern(pattern)
        tasks = [(name, label, f"무해 재현 (패턴 {pattern}, {origin})", str(p), None,
                  function(p.stat().st_size, params), args.cache_dir) for p in originals]
        run_tasks(name, tasks, args.jobs)
    return 0


if __name__ == "__main__":
    sys.exit(main())
