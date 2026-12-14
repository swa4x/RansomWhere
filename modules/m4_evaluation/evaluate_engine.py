"""
evaluate_engine.py — 복합 복구 엔진의 실험군 비교와 Ablation (M4)

같은 문서, 같은 손상 조건, 같은 지표로 실험군을 비교한다. 손상 조건은 evaluate_family_deflate.py 와 같다
(팀 패턴 12개 설정의 손상 구간을 원본 사본에 0xA5 로 덮어쓴 '무해 재현' + Medusa 검증용 피해 파일).
복구 함수에는 손상본과 손상 구간만 준다. 원본은 채점에만 쓴다.

실험군 (본문 텍스트)
    B1  일반 ZIP 열기 (Python zipfile)                     B2  기존 추출 (extractor.extract)
    A   B2 + 기존 재동기화 (로컬 헤더로 찾은 엔트리)        B   A + 떠돌이 블록 탐색
    C   B2 + 목차(CD) 보조 탐색                             D   C + 재동기화 전부 + 떠돌이 블록
    E   D + 문자 조각 (= Final 의 텍스트)                   G   재조립 (strict / extended)
    Ablation: Final 에서 CD / 재동기화 / 떠돌이 블록 / 조각 을 하나씩 뺀 것
    각 실험군마다 '요소 단위'(hp:t 가 통째로 일치) 와 '조각 포함'(엄격 대응) 을 따로 낸다.
    떠돌이 블록의 결과는 소속을 몰라 요소도 조각으로만 센다.

실행:  python3 modules/m4_evaluation/evaluate_engine.py --originals <폴더> [--victims <sim_medusa_v4>] [--run 이름,...]
출력:  results/evaluation/engine/docs_<run>.csv
"""
import argparse
import csv
import hashlib
import html
import re
import io
import json
try:
    import resource                    # Unix 전용. Windows 에는 없다
except ImportError:
    resource = None
import sys
import time
import zipfile
from collections import Counter
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for folder in ("common", "m2_detector", "m3_recovery", "m4_evaluation"):
    sys.path.insert(0, str(ROOT / "modules" / folder))
sys.path.insert(0, str(ROOT / "modules"))
import detector                                                   # noqa: E402
import evaluate_family_deflate as F                               # noqa: E402  분류·채점 함수 재사용
from evaluate_family_deflate import D, MIB, RUNS, get_pattern, truth_elements, prefix_elements, aligned_chars  # noqa: E402
import engine                                                     # noqa: E402
import rebuild                                                    # noqa: E402
from extractor import section_text                                # noqa: E402

OUT_DIR = ROOT / "results" / "evaluation" / "engine"
TEMPLATE = ROOT / "modules" / "m3_recovery" / "blank_template.hwpx"
GROUPS = ["B1", "B2", "A", "B", "C", "D", "E", "H", "noCD", "noResync"]
FIELDS = (["run", "label", "source", "file", "size", "size_group", "akira_mode", "full_encrypted", "body_damaged",
           "truth_chars", "cause"]
          + [f"{g}_elem" for g in GROUPS] + [f"{g}_frag" for g in GROUPS]
          + ["not_in_truth_base", "not_in_truth_final", "frag_other_xml", "frag_wrong", "dup_chars",
             "cd_records", "cd_eocd", "cd_located", "cd_complete", "cd_candidates", "cd_sections", "cd_section_gain",
             "orphan_segments", "orphan_chars_ok", "orphan_chars_other", "orphan_chars_wrong",
             "entries", "entries_complete_base", "entries_complete_final", "entries_partial_final",
             "images", "images_complete_base", "images_complete_final", "images_decodable_final",
             "images_partial", "images_partial_prefix_decodable",
             "preview_base", "preview_final", "preview_chars_ok", "preview_chars_new", "preview_only",
             "strict_zip", "strict_xml", "strict_refs", "strict_body", "strict_text", "strict_false",
             "strict_order", "strict_images", "strict_template", "strict_header_doc",
             "ext_zip", "ext_xml", "ext_refs", "ext_text_appendix_ok", "ext_appendix_chars", "ext_false",
             "ext_false_samples",
             "dangling_images", "style_refs_fixed",
             "base_ms", "final_ms", "orphan_ms", "rebuild_ms", "maxrss_mb", "error"])
IMAGE_EXT = engine.IMAGE_EXT
_TEMPLATE = {}


def decodable(payload):
    try:
        from PIL import Image
        with Image.open(io.BytesIO(payload)) as image:
            image.load()
        return True
    except Exception:
        return False


def prefix_decodable(payload):
    try:
        from PIL import Image, ImageFile
        ImageFile.LOAD_TRUNCATED_IMAGES = True
        with Image.open(io.BytesIO(payload)) as image:
            image.load()
        ImageFile.LOAD_TRUNCATED_IMAGES = False
        return True
    except Exception:
        return False


def ordered_fragments(fragments, truth, lead):
    """조각을 순서대로 한 번씩만 원본 요소에 대응 (엄격). 반환: 일치 글자 수"""
    joined = "\x00".join(truth)
    cursor = len("\x00".join(truth[:lead]))
    matched = 0
    for text in fragments:
        at = joined.find(text, cursor)
        if at >= 0:
            matched += len(text)
            cursor = at + len(text)
    return matched


def evaluate_document(task):
    run, label, source, original_path, victim_path, ranges, cache_dir = task
    original_path = Path(original_path)
    row = dict.fromkeys(FIELDS, "")
    row.update(run=run, label=label, source=source, file=original_path.name)
    try:
        raw, sections = F.load_structure(original_path, Path(cache_dir) if cache_dir else None)
        size = len(raw)
        ranges = [tuple(r) for r in ranges]
        row.update(size=size, size_group="1MiB 미만" if size < MIB else "1MiB 이상",
                   full_encrypted=int(sum(e - s for s, e in ranges) >= size),
                   akira_mode=("small" if size <= F.AKIRA_SMALL_LIMIT else "large") if run.replace("_victims", "") in F.AKIRA_RUNS else "")
        classes = {s["name"]: F.classify_section(s, ranges)[0] for s in sections}
        row["body_damaged"] = int(any(c != "A" for c in classes.values()))
        with zipfile.ZipFile(original_path) as archive:
            infos = [i for i in archive.infolist() if not i.is_dir()]
            truth_images = {i.filename: i.CRC for i in infos if i.filename.lower().endswith(IMAGE_EXT)}
            truth_all = {i.filename: i.CRC for i in infos}

        if victim_path:
            damaged = Path(victim_path).read_bytes()
            detector.identify = F.REAL_IDENTIFY
            given = None
        else:
            buffer = bytearray(raw)
            for s, e in ranges:
                buffer[s:e] = bytes([F.FILL]) * (e - s)
            damaged = bytes(buffer)
            info = {"family": run, "ranges": list(ranges), "content_end": len(damaged), "mode": label, "note": ""}
            detector.identify = lambda data, _info=info: _info
            given = list(ranges)

        t0 = time.perf_counter()
        base_only = engine.extract(damaged)
        t1 = time.perf_counter()
        result = engine.recover(damaged, damage_ranges=given, use_orphan=True)   # 떠돌이 탐색은 따로 재려고 켠다
        t2 = time.perf_counter()
        orphan_ms = round(result["orphan"].get("seconds", 0) * 1000, 2)
        # final_ms 는 기본 설정(떠돌이 탐색 꺼짐)의 시간이다. 떠돌이 탐색에 든 시간은 orphan_ms 로 따로 둔다.
        row.update(base_ms=round((t1 - t0) * 1000, 2), final_ms=round((t2 - t1) * 1000 - orphan_ms, 2),
                   orphan_ms=orphan_ms)

        # ---- 본문 텍스트: 재료를 출처별로 나눈다
        base_items = {i["name"]: i for i in base_only["items"]}
        zip_sections = {}
        try:
            with zipfile.ZipFile(io.BytesIO(damaged)) as archive:
                for name in archive.namelist():
                    if D.SECTION_RE.match(name):
                        try:
                            zip_sections[name] = truth_elements(archive.read(name))
                        except Exception:
                            pass
        except Exception:
            pass
        truth_all_elems, lists = [], {g: [] for g in GROUPS}
        per_section = {g: 0 for g in GROUPS}
        frag_sets = {g: 0 for g in GROUPS}
        other_xml = wrong = 0
        cd_sections = cd_gain = 0
        for section in sections:
            name, xml = section["name"], section["xml"]
            truth = truth_elements(xml)
            truth_all_elems += truth
            item = base_items.get(name)
            base = []
            if item is not None:
                base = truth_elements(item["payload"]) if item["status"] == "complete" else prefix_elements(item["payload"])
            sec = result["sections"].get(name)
            from_cd = sec is not None and sec["origin"] == "cd"
            cd_base = []
            if from_cd and sec["payload"]:
                cd_base = truth_elements(sec["payload"]) if sec["grade"] == engine.COMPLETE else prefix_elements(sec["payload"])
            r_elems = sec["resync_elements"] if sec else []
            r_frags = sec["resync_fragments"] if sec else []
            cd_sections += from_cd
            pieces = {
                "B1": (zip_sections.get(name, []), []),
                "B2": (base, []),
                "A": (base + ([] if from_cd else r_elems), [] if from_cd else r_frags),
                "C": (base or cd_base, []),
                "D": ((base or cd_base) + r_elems, r_frags),
                "noCD": (base + ([] if from_cd else r_elems), [] if from_cd else r_frags),
                "noResync": (base or cd_base, []),
            }
            # E = 최종(기본 설정: 떠돌이 탐색 꺼짐),  B = A + 떠돌이,  H = E + 떠돌이(선택 기능을 켰을 때)
            pieces["B"], pieces["E"], pieces["H"] = pieces["A"], pieces["D"], pieces["D"]
            for group, (elems, frags) in pieces.items():
                lists[group] += elems
                per_section[group] += aligned_chars(elems, truth) if truth else 0   # 본문마다 따로 맞춘다
                lead = 0
                while lead < min(len(elems), len(truth)) and elems[lead] == truth[lead]:
                    lead += 1
                frag_sets[group] += ordered_fragments(frags, truth, lead)
            if from_cd:
                cd_gain += aligned_chars(cd_base + r_elems, truth) if truth else 0
            joined = "\x00".join(truth)
            for text in r_frags:
                if text in joined:
                    continue
                if text.encode() in xml or html.escape(text, quote=False).encode() in xml:
                    other_xml += len(text)
                else:
                    wrong += len(text)

        truth_chars = sum(len(t) for t in truth_all_elems)
        joined_all = "\x00".join(truth_all_elems)
        all_xml = b"\x00".join(s["xml"] for s in sections)
        orphan = result["orphan"]
        orphan_ok = orphan_other = orphan_wrong = 0
        for text in orphan["elements"] + orphan["fragments"]:
            if text in joined_all:
                orphan_ok += len(text)
            elif text.encode() in all_xml or html.escape(text, quote=False).encode() in all_xml:
                orphan_other += len(text)
            else:
                orphan_wrong += len(text)
        for group in GROUPS:
            matched = per_section[group] if truth_chars else 0
            # (문서 전체를 한 번에 맞추면 본문이 100개가 넘는 문서에서 계산 한도를 넘어 앞뒤만 세게 된다)
            row[f"{group}_elem"] = matched
            extra = orphan_ok if group in ("B", "H") else 0
            row[f"{group}_frag"] = min(matched + frag_sets[group] + extra, truth_chars)
        for group in ("B1", "B2", "C", "noResync"):                 # 조각을 쓰지 않는 실험군
            row[f"{group}_frag"] = row[f"{group}_elem"]
        final_elems = lists["E"]
        row.update(truth_chars=truth_chars,
                   not_in_truth_base=sum((Counter(lists["B2"]) - Counter(truth_all_elems)).values()),
                   not_in_truth_final=sum((Counter(final_elems) - Counter(truth_all_elems)).values()),
                   frag_other_xml=other_xml, frag_wrong=wrong,
                   dup_chars=sum(len(t) for t, n in (Counter(final_elems) - Counter(truth_all_elems)).items() for _ in range(n)
                                 if t in truth_all_elems),
                   cd_records=result["cd"]["records"], cd_eocd=int(result["cd"]["eocd"]),
                   cd_located=result["cd"]["located"], cd_complete=result["cd"]["complete"],
                   cd_candidates=result["cd"]["candidates"], cd_sections=cd_sections, cd_section_gain=cd_gain,
                   orphan_segments=orphan["segments"], orphan_chars_ok=orphan_ok, orphan_chars_other=orphan_other,
                   orphan_chars_wrong=orphan_wrong)

        # ---- 엔트리, 이미지, 미리보기
        def crc_ok(entry):
            import zlib
            return entry["grade"] == engine.COMPLETE and truth_all.get(entry["name"]) == (zlib.crc32(entry["payload"]) & 0xFFFFFFFF)
        final_entries = {}
        for entry in result["entries"]:
            final_entries.setdefault(entry["name"], entry)
        complete_final = [e for e in final_entries.values() if crc_ok(e)]
        complete_base = [e for e in final_entries.values() if e["origin"] == "lfh" and crc_ok(e)]
        images_final = [e for e in complete_final if e["name"] in truth_images]
        partial_images = [e for e in final_entries.values()
                          if e["grade"] == engine.PARTIAL and e["name"] in truth_images]
        row.update(entries=len(truth_all), entries_complete_base=len(complete_base),
                   entries_complete_final=len(complete_final),
                   entries_partial_final=sum(1 for e in final_entries.values() if e["grade"] == engine.PARTIAL),
                   images=len(truth_images),
                   images_complete_base=sum(1 for e in complete_base if e["name"] in truth_images),
                   images_complete_final=len(images_final),
                   images_decodable_final=sum(1 for e in images_final if decodable(e["payload"])),
                   images_partial=len(partial_images),
                   images_partial_prefix_decodable=sum(
                       1 for e in partial_images[:40] if prefix_decodable(e["payload"])))
        preview = result["preview"]
        recovered_text = "\x00".join(final_elems)
        ok = new = 0
        if preview:
            cursor = 0
            for line in (x.strip() for x in preview["text"].splitlines()):
                if len(line) < 2:
                    continue
                at = joined_all.find(line, cursor)
                if at >= 0:                                        # 미리보기 줄이 원본 요소와 같은 순서로 나오면 인정
                    ok += len(line)
                    cursor = at + len(line)
                    if line not in recovered_text:
                        new += len(line)
        row.update(preview_base=int(bool(base_only["preview"])), preview_final=int(bool(preview)),
                   preview_chars_ok=ok, preview_chars_new=new,
                   preview_only=int(bool(preview) and row["E_elem"] == 0 and truth_chars > 0))

        # ---- 재조립 (strict / extended)
        if "t" not in _TEMPLATE:
            _TEMPLATE["t"] = rebuild.load_template(TEMPLATE) if TEMPLATE.is_file() else {}
        t3 = time.perf_counter()
        truth_by_name = {s["name"]: truth_elements(s["xml"]) for s in sections}
        final_result = dict(result, orphan={"elements": [], "fragments": [], "segments": 0, "scanned_bytes": 0,
                                            "skipped_large_gaps": 0})      # 재조립은 기본 설정(떠돌이 꺼짐)으로 평가
        for key, mode in (("strict", "strict"), ("ext", "extended")):
            built, report = rebuild.rebuild(final_result, _TEMPLATE["t"], mode)
            matched = 0
            try:
                with zipfile.ZipFile(io.BytesIO(built)) as archive:
                    zip_ok = int(archive.testzip() is None)
                    for name in archive.namelist():                 # 본문마다 따로 맞춘다 (문서 전체를 한 번에 맞추면
                        if not F.SECTION.match(name):               #  본문이 많은 문서에서 계산 한도를 넘는다)
                            continue
                        texts = truth_elements(archive.read(name))
                        cut = next((i for i, t in enumerate(texts) if t.startswith(rebuild.MARK)), len(texts))
                        if truth_by_name.get(name):
                            matched += aligned_chars(texts[:cut], truth_by_name[name])
                original, generated = rebuild.document_text(built)
            except Exception:
                zip_ok, original, generated, matched = 0, [], [], 0
            refs_ok = int(report["dangling_style_refs"] == 0 and not report["dangling_image_refs"])
            row.update({f"{key}_zip": zip_ok, f"{key}_xml": int(not report["xml_errors"]), f"{key}_refs": refs_ok})
            if key == "strict":
                found_chars = sum(len(t) for t in original)
                images_kept = 0
                with zipfile.ZipFile(io.BytesIO(built)) as archive:
                    for name, crc in truth_images.items():
                        if name in archive.namelist() and archive.getinfo(name).CRC == crc:
                            images_kept += 1
                absent = Counter(original) - Counter(truth_all_elems)          # 원본에 아예 없는 요소
                row.update(strict_body=int(report["body_from_document"]), strict_text=matched,
                           strict_false=sum(len(t) * n for t, n in absent.items()),
                           strict_order=int(found_chars == matched),
                           strict_images=images_kept, strict_template=report["counts"]["template"],
                           strict_header_doc=int(report["header_from_document"]),
                           dangling_images=len(report["dangling_image_refs"]), style_refs_fixed=report["style_refs_fixed"])
            else:
                appendix = [t for t in generated if not t.startswith(rebuild.MARK)]
                flat = lambda text: "".join(ch if ch >= " " or ch == "\t" else " " for ch in text)   # noqa: E731
                flat_truth = flat(joined_all.replace("\x00", "\x01")).replace("\x01", "\x00")
                flat_xml = flat(html.unescape(all_xml.decode("utf-8", "replace")))
                flat_preview = flat(preview["text"]) if preview else ""
                # 부록은 읽힌 순서대로 이은 글이다. □(읽지 못한 자리)에서 끊어 조각별로 대조한다.
                appendix = [piece for t in appendix for piece in t.split(engine.HOLE) if piece.strip()]
                flat_truth_joined = flat_truth.replace("\x00", "")          # 이어진 요소 사이의 태그 경계를 넘는 조각
                # 이은 글은 □ 앞뒤에 표시용 공백이 붙고 태그 경계를 넘어 이어지므로, "원본에 없는 글자"는
                # 공백과 태그를 걷어낸 원문과 대조해서 판정한다.
                squeeze = lambda text: re.sub(r"\s+", "", text)                       # noqa: E731
                plain_all = squeeze(html.unescape(re.sub(rb"<[^>]*>", b"", all_xml).decode("utf-8", "replace")))
                good = sum(len(t) for t in appendix if t in flat_truth or t in flat_truth_joined)
                # □ 옆에 붙은 표시용 공백은 떼고 대조한다 (본문이 아닌 XML 의 글자도 flat_xml 로 걸러지도록)
                unmatched = [t for t in appendix
                          if t not in flat_truth and t not in flat_truth_joined and t.strip() not in flat_xml
                          and squeeze(t) not in plain_all
                          and not (t.strip() and t.strip() in flat_preview)]
                # 원인을 볼 수 있게 대조에 실패한 토막의 앞부분을 남긴다 (최대 5개, 토막마다 80자)
                row.update(ext_text_appendix_ok=good, ext_appendix_chars=sum(len(t) for t in appendix),
                           ext_false=sum(len(t) for t in unmatched),
                           ext_false_samples=" ‖ ".join(t.strip()[:80] for t in unmatched[:5]))
        row["rebuild_ms"] = round((time.perf_counter() - t3) * 1000, 2)

        cause_rows = [F.CAUSE[c] for c in classes.values() if c in F.CAUSE]
        row["cause"] = "; ".join(f"{k}:{v}" for k, v in Counter(classes.values()).items())
        # 최대 메모리는 Unix 에서만 잰다 (Windows 에서는 0 으로 둔다)
        row["maxrss_mb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1) if resource else 0
    except Exception as error:
        row["error"] = f"{type(error).__name__}: {error}"
    finally:
        detector.identify = F.REAL_IDENTIFY
    return row


def run_tasks(name, tasks, jobs):
    with Pool(jobs, maxtasksperchild=25) as pool:
        rows = pool.map(evaluate_document, tasks, chunksize=1)
    rows.sort(key=lambda r: r["file"])
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with (OUT_DIR / f"docs_{name}.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    good = [r for r in rows if not r["error"] and r["truth_chars"]]
    total = sum(r["truth_chars"] for r in good) or 1
    show = lambda key: f"{sum(r[key] for r in good) / total:6.2%}"   # noqa: E731
    print(f"[{name}] 오류 {sum(1 for r in rows if r['error'])} | 합산 요소: B2 {show('B2_elem')} A {show('A_elem')} "
          f"C {show('C_elem')} D {show('D_elem')} | 조각 포함 E {show('E_frag')} | CD 엔트리 "
          f"{sum(r['cd_located'] or 0 for r in rows if not r['error'])} (CRC {sum(r['cd_complete'] or 0 for r in rows if not r['error'])})"
          f" | 떠돌이 {sum(r['orphan_segments'] or 0 for r in rows if not r['error'])}", flush=True)
    for r in [r for r in rows if r["error"]][:3]:
        print("   ", r["file"][:40], r["error"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--originals", required=True)
    parser.add_argument("--victims", default=None)
    parser.add_argument("--run", default=None)
    parser.add_argument("--cache-dir", default=None)
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    originals = sorted(Path(args.originals).glob("*.hwpx"))
    if args.cache_dir:
        Path(args.cache_dir).mkdir(parents=True, exist_ok=True)
    if args.victims:
        by_sha = {hashlib.sha256(p.read_bytes()).hexdigest(): p for p in originals}
        by_name = {p.name: p for p in originals}
        tasks = []
        name = Path(args.victims).name.replace("sim_", "", 1) + "_victims"     # dataset/sim_<실행 이름> → <실행 이름>_victims
        for victim in sorted(Path(args.victims).glob("*.hwpx")):
            label = Path(args.victims) / "labels" / f"{victim.stem}.json"
            if label.is_file():
                meta = json.loads(label.read_text(encoding="utf-8"))
                # 라벨의 원본 표시: 팀 시뮬레이터는 original_sha256 / original_file, 이전 배치는 source_sha256
                source = (by_sha.get(meta.get("source_sha256") or meta.get("original_sha256"))
                          or by_name.get(meta.get("original_file", "")))
                if source is not None:
                    tasks.append((name, f"{name} (검증용 피해 파일)", "검증용 피해 파일 + 팀 판별",
                                  str(source), str(victim), meta["encrypted_ranges"], args.cache_dir))
        if not tasks:
            print(f"[{name}] 라벨과 짝이 맞는 원본을 찾지 못했습니다 (피해 문서 폴더: {args.victims}, 원본 폴더: {args.originals})")
            return 1
        run_tasks(name, tasks, args.jobs)
        return 0
    wanted = set(args.run.split(",")) if args.run else None
    for name, label, pattern, params, origin in RUNS:
        if wanted and name not in wanted:
            continue
        function = get_pattern(pattern)
        tasks = [(name, label, f"무해 재현 ({pattern})", str(p), None, function(p.stat().st_size, params),
                  args.cache_dir) for p in originals]
        run_tasks(name, tasks, args.jobs)
    return 0


if __name__ == "__main__":
    sys.exit(main())
