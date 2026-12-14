"""
run_all.py — 전체 실험을 한 번에 돌리고 결과를 파일 하나로 모은다

    1) 피해 문서가 없으면 시뮬레이터로 만든다 (--fresh 를 주면 항상 새로 만든다)
         simulator.RUNS 의 실행마다 dataset/sim_<실행 이름> (11개 패밀리, 13개 실행)
    2) 원본마다 감염 결과를 예측한다          (ceiling.py 의 계산)
    3) 피해 문서마다 패밀리 판별·판정·추출·채점을 한다   (evaluate.py 의 계산)
    4) 패밀리별 복구 상한을 예측한다           (PATTERN_RUNS 의 패턴마다 ceiling.py 계산, --no-patterns 로 생략)
    5) 복합 복구(목차 + DEFLATE 부분 복구 + 재조립)를 같은 피해 문서로 잰다   (evaluate_engine.py, --no-engine 으로 생략)
         판별까지 도구가 스스로 한 결과다. results/evaluation/engine/docs_<실행 이름>_victims.csv 가 생긴다
    6) 테스트 여덟 개를 돌린다                 (--no-tests 로 생략)
    7) results/report.html, report.csv, patterns.csv 를 쓴다

report.html 은 브라우저에서 바로 열리는 한 장짜리 결과 문서다. 표의 제목을 누르면 그 열로 정렬된다.

실행:
    python run_all.py
    python run_all.py --fresh        피해 문서를 새로 만들고 시작
    python run_all.py --no-tests     테스트 생략 (빠름)
    python run_all.py --no-open      끝난 뒤 브라우저를 열지 않음
    python run_all.py --no-patterns  패밀리별 복구 상한 예측 생략
    python run_all.py --no-engine    복합 복구 평가 생략 (순수 Python 이라 수 분 걸릴 수 있다)
    python run_all.py --runs medusa_v4,royal   일부 실행만 (이름은 simulator.RUNS)

피해 문서를 만들 패밀리와 설정은 modules/m1_simulator/simulator.py 의 RUNS,
복구 상한만 예측할 패턴은 아래 PATTERN_RUNS 를 고치면 된다.
"""
import csv
import html
import os
import subprocess
import sys
import time
import webbrowser
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for folder in ("common", "m1_simulator", "m2_detector", "m3_recovery", "m4_evaluation"):
    sys.path.insert(0, str(ROOT / "modules" / folder))
sys.path.insert(0, str(ROOT / "modules"))
import simulator                      # noqa: E402
from ceiling import predict           # noqa: E402
from evaluate import evaluate_one, RANGE_RESULTS   # noqa: E402
from patterns import module_of        # noqa: E402

ORIGINALS = ROOT / "dataset" / "originals"
TESTS = ("test_detector.py", "test_footer.py", "test_extractor.py", "test_patterns.py", "test_identify.py",
         "test_engine.py", "test_probe.py", "test_deflate_family.py")
ENGINE_DIR = ROOT / "results" / "evaluation" / "engine"
FAMILY_NAMES = {"medusa": "Medusa", "royal": "Royal", "rhysida": "Rhysida", "blackcat": "BlackCat",
                "agenda": "Agenda", "akira": "Akira", "play": "Play", "hyflock": "HYFLOCK", "lockbit": "LockBit",
                "darkside": "DarkSide", "blackmatter": "BlackMatter", "unknown": "미상", "clean": "감염 아님"}

# 패밀리별 비교에 쓸 패턴: (보고서에 보일 이름, 패턴 이름, 설정)
PATTERN_RUNS = [
    ("Medusa", "medusa_interval", None),
    ("Rhysida", "rhysida_chunk", None),
    ("Royal (-ep 50)", "royal_partial", None),
    ("BlackCat Auto (hwpx)", "blackcat_auto", {"extension": "hwpx"}),
    ("Agenda percent (n=1, p=1)", "agenda_percent", None),
    ("Agenda percent (n=1, p=10)", "agenda_percent", {"p": 10}),
    ("Agenda percent (n=1, p=50)", "agenda_percent", {"p": 50}),
    ("Agenda percent (n=10, p=5, 1MiB 단위)", "agenda_percent", {"n": 10, "p": 5, "unit": 1024 * 1024, "overrun": 1, "gap_or_unit": True}),
    ("Agenda fast (fast=1)", "agenda_fast", None),
    ("BlackCat SmartPattern [10485760, 10]", "blackcat_smartpattern", None),
    ("Akira (-n 50)", "akira_auto", None),
    ("Akira (-n 15)", "akira_auto", {"percent": 15}),
    ("Play 하나 걸러 (관찰)", "play_alternate", None),
    ("Play 첫·마지막 (정적 분석)", "play_firstlast", None),
    ("HYFLOCK (앞 4 KB)", "hyflock_prefix", None),
    ("LockBit 2.0 (앞 4 KB)", "lockbit_head", None),
    ("DarkSide FAST (앞 512 KB)", "darkside_fast", None),
    ("BlackMatter (앞 1 MiB)", "blackmatter_head", None),
]
SMALL = 1024 * 1024          # 크기 구간 경계: 1MB 미만 / 이상
STATES = ("정상", "부분손상", "암호화", "식별불가")


def run_tests():
    """테스트 파일마다 (이름, 통과 여부, 마지막 줄들)"""
    results = []
    for name in TESTS:
        path = ROOT / "tests" / name
        if not path.exists():
            results.append((name, None, "파일 없음"))
            continue
        done = subprocess.run([sys.executable, str(path)], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", env={**os.environ, "PYTHONUTF8": "1"})
        lines = [line for line in (done.stdout + done.stderr).splitlines() if line.strip()]
        summary = next((line for line in reversed(lines) if line.startswith("Ran ")), "")
        results.append((name, done.returncode == 0, summary + (" / " + lines[-1] if lines else "")))
    return results


def collect(runs):
    """실행마다, 문서마다 예측(원본)과 채점(피해 문서)을 합친 행"""
    rows = []
    for run_name, family, pattern, params in runs:
        victims = sorted(simulator.run_dir(run_name).glob("*.hwpx"))
        for index, victim in enumerate(victims, 1):
            scored = evaluate_one(victim)
            original_name = victim.stem[:-len("_" + family)] + ".hwpx"
            if family == "medusa":
                predicted = predict(ORIGINALS / original_name)                  # 지금까지처럼 간격표로 예측
            else:
                predicted = predict(ORIGINALS / original_name, pattern, params)
            row = {"run": run_name, "family": family, "file": original_name, "size": predicted["size"],
                   "interval": predicted["interval"] if family == "medusa" else "",
                   "family_found": scored["family_found"], "family_ok": scored["family_ok"],
                   "mode_found": scored["mode_found"], "confidence": scored["confidence"],
                   "ranges_result": scored["ranges_result"], "full": scored["full"],
                   "entries": predicted["entries"]}
            row.update({state: predicted[state] for state in STATES})
            row.update({
                "normal_rate": predicted["normal_rate"], "ceiling_rate": predicted["ceiling_rate"],
                "section_정상": predicted["section_정상"], "section_부분손상": predicted["section_부분손상"],
                "section_못건짐": predicted["section_못건짐"],
                "text_chars": scored["text_chars"],
                "text_standard_zip": scored["text_standard_zip"], "text_intact_only": scored["text_intact_only"],
                "text_proposed": scored["text_proposed"], "wrong_chars": scored["wrong_chars"],
                "text_closed_only": scored["text_closed_only"], "tail_chars": scored["tail_chars"],
                "tail_sections": scored["tail_sections"],
                "directory_read": scored["directory_read"], "headerless": scored["headerless"],
                "headerless_recovered": scored["headerless_recovered"], "listed_lost": scored["listed_lost"],
                "entries_complete": scored["entries_complete"],
                "images": scored["images"], "images_complete": scored["images_complete"],
                "preview_chars": scored["preview_chars"],
            })
            rows.append(row)
            if index % 20 == 0 or index == len(victims):
                print(f"  [{run_name}] 처리 {index}/{len(victims)}")
    return rows


def collect_patterns():
    """원본마다, PATTERN_RUNS 의 패턴마다 ceiling.predict 결과. 한 패턴이 실패해도 나머지는 계속한다."""
    originals = sorted(ORIGINALS.glob("*.hwpx"))
    rows, errors = [], {}
    for label, pattern, params in PATTERN_RUNS:
        try:
            for path in originals:
                r = predict(path, pattern, params)
                rows.append({"label": label, "pattern": pattern, "params": params or {}, **r})
        except Exception as error:                       # noqa: BLE001
            errors[label] = f"{type(error).__name__}: {error}"
            rows = [r for r in rows if r["label"] != label]
        print(f"  {label}: {'실패 - ' + errors[label] if label in errors else '완료'}")
    return rows, errors


def run_engine(runs):
    """실행마다 evaluate_engine.py 를 피해 문서 폴더(dataset/sim_<실행 이름>)로 돌리고 summarize_engine.py 로 모은다.

    반환: {실행 이름: 실패 사유}  (비어 있으면 모두 성공)
    """
    folder = ROOT / "modules" / "m4_evaluation"
    env = {**os.environ, "PYTHONUTF8": "1"}
    jobs = str(max(1, min(4, os.cpu_count() or 1)))
    failed = {}

    def call(script, *arguments):
        done = subprocess.run([sys.executable, str(folder / script), *arguments], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", env=env)
        lines = [line for line in (done.stdout + done.stderr).splitlines() if line.strip()]
        return done.returncode == 0, lines

    for run in runs:
        name = run[0]
        target = ENGINE_DIR / f"docs_{name}_victims.csv"
        if target.exists():
            target.unlink()                                # 이전 실행의 결과가 섞이지 않게 한다
        ok, lines = call("evaluate_engine.py", "--originals", str(ORIGINALS), "--victims", str(simulator.run_dir(name)),
                         "--jobs", jobs)
        if not ok or not target.exists():
            failed[name] = lines[-1] if lines else "결과 파일이 만들어지지 않음"
            print(f"  [{name}] 실패 - {failed[name]}")
        else:
            print("  " + next((line for line in lines if line.startswith("[")), f"[{name}] 완료"))
    ok, lines = call("summarize_engine.py")
    if not ok:
        failed["summarize_engine.py"] = lines[-1] if lines else "실패"
        print(f"  요약 실패 - {failed['summarize_engine.py']}")
    return failed


def read_csv(path):
    if not path.is_file():
        return []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def engine_section(runs, failed):
    """1-3. 복합 복구: 같은 피해 문서에서 기존 방식과 견준 값 (evaluate_engine.py 가 잰 것)"""
    family = [r for r in read_csv(ENGINE_DIR / "engine_family.csv") if r["size_group"] == "전체"]
    rebuilt = {r["family"]: r for r in read_csv(ENGINE_DIR / "engine_rebuild.csv") if r["size_group"] == "전체"}
    show = lambda value, unit="%": "-" if value in ("", None) else f"{value}{unit}"     # noqa: E731
    summary = []
    for run in runs:
        name = run[0]
        docs = read_csv(ENGINE_DIR / f"docs_{name}_victims.csv")
        errors = sum(1 for r in docs if r["error"])
        for row in [r for r in family if r["family"].startswith(f"{name}_victims")]:
            built = rebuilt.get(row["family"], {})
            mode = row["family"][row["family"].index("["):] if "[" in row["family"] else ""
            summary.append([
                f"<b>{html.escape(name)}</b>" + (f"<div class='sub'>{html.escape(mode)}</div>" if mode else ""),
                row["documents"], show(row["B2_elem_mean"]), show(row["E_elem_mean"]), f"<b>{show(row['E_frag_mean'])}</b>",
                f"{show(row['B2_elem_pooled'])} → {show(row['E_frag_pooled'])}",
                f"{row['docs_gain_frag']}개", f"{int(row['added_frag_chars']):,}자",
                f"{row['elements_not_in_truth_final']}개 / {int(row['fragment_chars_wrong']):,}자",
                show(built.get("strict_zip_rate")), f"{built.get('strict_body_documents', '-')}개",
                show(built.get("header_from_document_rate")), show(row["final_ms_max"], " ms"),
                f"<b>{errors}개</b>" if errors else "0개",
            ])
    out = ("<h2>1-3. 복합 복구 (목차 + DEFLATE 부분 복구 + 재조립)</h2>"
           "<p class='note'>위 표와 같은 피해 문서를 engine.recover 로 다시 읽은 결과다 (판별도 도구가 스스로 한다). "
           "'기존'은 extractor.extract, '최종 (요소)'는 여는 태그부터 닫는 태그까지 확정된 &lt;hp:t&gt; 만 센 값이다. "
           "<b>'조각 포함'은 손상 구간 뒤에서 읽힌 문자 조각까지 센 별도 지표다. 요소 경계와 본문 안 위치를 확인하지 못한 글자라서 "
           "위 표의 '제안 방식' 복원율과 더하거나 같은 뜻으로 쓰면 안 된다.</b> "
           "비율은 문서별 값의 평균, '글자 합산'은 전체 글자 수 기준이다. 재조립본은 ZIP·XML 구조만 자동으로 검사하고 한글에서 열리는지는 확인하지 않는다. "
           "문서별 값은 results/evaluation/engine/docs_&lt;실행 이름&gt;_victims.csv 에 있다.</p>")
    if summary:
        out += table(["실행", "문서", "본문: 기존", "본문: 최종 (요소)", "본문: 조각 포함 (별도 지표)", "글자 합산: 기존 → 조각 포함",
                      "조각으로 늘어난 문서", "추가 조각 글자", "원본에 없는 것: 요소 / 조각 글자", "재조립 ZIP 통과",
                      "피해 문서 본문으로 재조립", "header.xml 확보", "처리 시간 최대", "오류"], summary)
    if failed:
        out += "<p class='note'><b>실패</b>: " + "; ".join(
            f"{html.escape(k)} → {html.escape(v)}" for k, v in failed.items()) + "</p>"
    return out


# ---------------------------------------------------------------- HTML 만들기
def pct(value):
    return "-" if value == "" or value is None else f"{value * 100:.1f}%"


def mean(values):
    values = [v for v in values if v != "" and v is not None]
    return sum(values) / len(values) if values else None


def table(headers, rows, sortable=False):
    head = "".join(f"<th>{html.escape(str(h))}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows)
    return f'<table class="{"sortable" if sortable else ""}"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


def bar(value):
    """복구 상한을 막대로 (0 ~ 100%)"""
    width = 0 if value is None else max(0.0, min(1.0, value)) * 100
    return (f"<span style='white-space:nowrap'><span class='bar'><span style='width:{width:.1f}%'></span></span>"
            f"<span class='barnum'>{pct(value)}</span></span>")


def pattern_section(prows, errors):
    """0. 패밀리별 복구 상한 비교"""
    if not prows and not errors:
        return ""
    labels = [label for label, _, _ in PATTERN_RUNS if label not in errors]
    summary = []
    for label in labels:
        g = [r for r in prows if r["label"] == label]
        small = [r for r in g if r["size"] < SMALL]
        large = [r for r in g if r["size"] >= SMALL]
        module = module_of(g[0]["pattern"])
        params = g[0]["params"]
        assumed = ", ".join(sorted(module.ASSUMED)) or "-"
        summary.append([
            f"<b>{html.escape(label)}</b><div class='sub'>{html.escape(g[0]['pattern'])}"
            + (f" {html.escape(str(params))}" if params else "") + "</div>",
            len(g), bar(mean([r["ceiling_rate"] for r in g])), pct(mean([r["normal_rate"] for r in g])),
            pct(mean([r["normal_bytes_rate"] for r in g])),
            pct(mean([r["ceiling_rate"] for r in small])), pct(mean([r["ceiling_rate"] for r in large])),
            f"{sum(1 for r in g if r['ceiling_rate'] == 0)}개",
            f"{sum(r['section_정상'] for r in g)} / {sum(r['section_부분손상'] for r in g)} / {sum(r['section_못건짐'] for r in g)}",
            f"<span class='sub'>{html.escape(assumed)}</span>",
        ])
    out = ("<h2>0. 패밀리별 복구 상한 비교 (예측)</h2>"
           "<p class='note'>원본 구조와 각 패밀리의 암호화 패턴만으로 계산한 예측값이다. 피해 문서를 만들어 판정한 결과가 아니다. "
           "비율은 문서별 값의 평균. '건질 것 없음'은 복구 상한이 0인 문서 수. "
           "'가정'은 자료에서 확인하지 못해 임시로 정한 항목이다 (modules/patterns 의 ASSUMED).</p>"
           + table(["패턴", "문서", "복구 상한 (정상+부분손상)", "정상 비율", "정상 바이트",
                    "복구 상한: 1MB 미만", "복구 상한: 1MB 이상", "건질 것 없음",
                    "본문 section: 정상 / 부분손상 / 못 건짐", "가정"], summary))
    if errors:
        out += "<p class='note'><b>실패한 패턴</b>: " + "; ".join(
            f"{html.escape(k)} → {html.escape(v)}" for k, v in errors.items()) + "</p>"

    # 문서 x 패턴 복구 상한
    by_file = {}
    for r in prows:
        by_file.setdefault(r["file"], {"size": r["size"]})[r["label"]] = r["ceiling_rate"]
    docs = [[html.escape(name), f"{info['size']:,}"] + [pct(info.get(label)) for label in labels]
            for name, info in sorted(by_file.items())]
    out += ("<h3>문서별 복구 상한</h3><p class='note'>열 제목을 누르면 정렬된다.</p>"
            + table(["문서", "크기(B)"] + labels, docs, sortable=True))
    return out


def family_section(rows, runs):
    """1. 패밀리별 결과: 판별 정확도와 복구율 (피해 문서에서 실제로 잰 값)"""
    summary = []
    for run_name, family, pattern, params in runs:
        g = [r for r in rows if r["run"] == run_name]
        if not g:
            continue
        partial = [r for r in g if not r["full"]]                # 전체 암호화가 아닌 문서
        wrong = {}
        for r in g:
            if not r["family_ok"]:
                wrong[r["family_found"]] = wrong.get(r["family_found"], 0) + 1
        missed = ", ".join(f"{FAMILY_NAMES.get(k, k)} {v}" for k, v in sorted(wrong.items())) or "-"
        summary.append([
            f"<b>{html.escape(FAMILY_NAMES.get(family, family))}</b><div class='sub'>{html.escape(run_name)}: {html.escape(pattern)}"
            + (f" {html.escape(str(params))}" if params else "") + "</div>",
            len(g), bar(mean([1.0 if r["family_ok"] else 0.0 for r in g])),
            (f"{pct(mean([1.0 if r['family_ok'] else 0.0 for r in partial]))} "
             f"<span class='sub'>({sum(1 for r in partial if r['family_ok'])}/{len(partial)})</span>") if partial else "-",
            f"<span class='sub'>{html.escape(missed)}</span>",
            " / ".join(str(sum(1 for r in g if r["ranges_result"] == k)) for k in RANGE_RESULTS),
            f"{len(g) - len(partial)}개", pct(mean([r["ceiling_rate"] for r in g])),
            pct(mean([r["text_standard_zip"] for r in g])), pct(mean([r["text_intact_only"] for r in g])),
            f"<b>{pct(mean([r['text_proposed'] for r in g]))}</b>",
            pct(mean([r["text_proposed"] for r in partial])),
            pct(mean([r["images_complete"] for r in g])),
        ])
    return ("<h2>1. 패밀리별 결과 (판별 → 복구)</h2>"
            "<p class='note'>피해 문서만 보고 패밀리를 판별한 뒤 그 구간으로 복구한 결과다. 비율은 문서별 값의 평균. "
            "'구간'은 판별한 암호화 구간을 라벨의 실제 구간과 비교한 것: 일치 / 안전(실제를 포함하지만 더 넓음) / "
            "위험(실제 암호화 구간을 놓침) / 모름(구간을 못 정해 CRC 가 맞는 엔트리만 건짐). "
            "'전체 암호화'는 평문이 남지 않아 복구 대상이 아닌 문서. '판별 정확도 (전체 암호화 제외)'는 평문이 남은 문서만으로 센 값이다 "
            "(푸터에 표시가 없는 패밀리는 전체 암호화된 문서를 원리상 판별할 수 없다). 복구 상한만 원본으로 예측한 값이다.</p>"
            + table(["패밀리", "문서", "판별 정확도", "판별 정확도 (전체 암호화 제외)", "잘못 판별", "구간: 일치 / 안전 / 위험 / 모름", "전체 암호화",
                     "복구 상한 (예측)", "본문 복원율: 일반 ZIP", "본문 복원율: 온전한 엔트리만", "본문 복원율: 제안 방식",
                     "제안 방식 (전체 암호화 제외)", "이미지 복구율"], summary))


def tail_section(rows, runs):
    """1-1. 잘린 끝 조각을 넣기 전과 후"""
    summary = []
    for run_name in [run[0] for run in runs] + ["전체"]:
        g = rows if run_name == "전체" else [r for r in rows if r["run"] == run_name]
        if not g:
            continue
        before, after = mean([r["text_closed_only"] for r in g]), mean([r["text_proposed"] for r in g])
        diff = f"+{(after - before) * 100:.2f}%p" if before is not None and after is not None else "-"
        summary.append([html.escape(run_name), len(g), sum(r["section_부분손상"] for r in g), sum(r["tail_sections"] for r in g),
                        pct(before), f"<b>{pct(after)}</b>", diff, f"{sum(r['tail_chars'] for r in g):,}자"])
    return ("<h2>1-1. 잘린 끝 조각 포함 효과</h2>"
            "<p class='note'>부분손상 section 은 XML 이 중간에서 끝난다. '이전'은 닫힌 &lt;hp:t&gt; 만 쓴 값, "
            "'이후'는 열린 채 끝난 마지막 &lt;hp:t&gt; 안의 글자까지 쓴 값이다 (위 표의 '제안 방식'은 이후 값). "
            "늘어나는 양은 부분손상 section 하나에 많아야 문장 조각 하나다. 늘어난 글자도 원본과 대조해 맞는 것만 센다.</p>"
            + table(["실행", "문서", "부분손상 section (예측)", "끝 조각을 얻은 section", "본문 복원율: 이전", "본문 복원율: 이후",
                     "차이", "늘어난 글자"], summary))


def directory_section(rows, runs):
    """1-2. 목차(중앙 디렉터리)를 읽은 결과"""
    summary = []
    for run_name in [run[0] for run in runs] + ["전체"]:
        g = rows if run_name == "전체" else [r for r in rows if r["run"] == run_name]
        if not g:
            continue
        read = [r for r in g if r["directory_read"]]
        summary.append([html.escape(run_name), len(g), f"{len(read)}개", sum(r["entries"] for r in read),
                        sum(r["listed_lost"] for r in read), sum(r["headerless"] for r in read),
                        f"<b>{sum(r['headerless_recovered'] for r in read)}</b>"])
    return ("<h2>1-2. 목차 읽기</h2>"
            "<p class='note'>파일 끝의 목차(중앙 디렉터리)가 평문으로 남은 문서에서는 원래 엔트리의 이름과 크기를 모두 안다. "
            "'잃은 엔트리'는 목차에는 있지만 건지지 못한 것, '목차로만 아는 엔트리'는 그중 로컬 헤더가 암호화돼 헤더로는 찾을 수 없던 것이다. "
            "헤더와 데이터가 붙어 있어서 헤더가 암호화되면 데이터 첫 바이트도 대개 암호화돼 있다. "
            "그래서 '목차로 새로 건진 엔트리'는 드물고, 목차의 쓸모는 무엇을 잃었는지 보여 주는 데 있다.</p>"
            + table(["실행", "문서", "목차를 읽은 문서", "그 문서들의 원래 엔트리", "잃은 엔트리", "목차로만 아는 엔트리",
                     "목차로 새로 건진 엔트리"], summary))


def build_html(rows, tests, seconds, prows=(), perrors=None, runs=(), engine_html=""):
    parts = [pattern_section(list(prows), perrors or {}), family_section(rows, runs), tail_section(rows, runs),
             directory_section(rows, runs), engine_html]

    # 2. Medusa 간격별 요약
    medusa = [r for r in rows if r["family"] == "medusa"]
    intervals = sorted({r["interval"] for r in medusa})
    summary = []
    for interval in intervals:
        g = [r for r in medusa if r["interval"] == interval]
        no_text = [r for r in g if r["text_chars"] and not r["text_proposed"]]
        summary.append([
            f"I={interval}", len(g), pct(mean([r["normal_rate"] for r in g])), pct(mean([r["ceiling_rate"] for r in g])),
            pct(mean([r["text_standard_zip"] for r in g])), pct(mean([r["text_intact_only"] for r in g])),
            f"<b>{pct(mean([r['text_proposed'] for r in g]))}</b>", pct(mean([r["images_complete"] for r in g])),
            f"{len(no_text)}개 (그중 미리보기 있음 {sum(1 for r in no_text if r['preview_chars'])}개)",
        ])
    if summary:
        parts.append("<h2>2. Medusa 간격별 요약</h2><p class='note'>비율은 문서별 값의 평균이다. 정상 비율과 복구 상한은 원본만으로 예측한 값이고, 나머지는 피해 문서에서 실제로 건진 결과다.</p>"
                     + table(["간격", "문서 수", "정상 비율", "복구 상한 (정상+부분손상)", "본문 복원율: 일반 ZIP", "본문 복원율: 온전한 엔트리만",
                              "본문 복원율: 제안 방식", "이미지 복구율", "본문을 못 얻은 문서"], summary))

    # 3. 엔트리 상태 합계 (예측)
    states = []
    for run_name in [run[0] for run in runs] + ["전체"]:
        g = rows if run_name == "전체" else [r for r in rows if r["run"] == run_name]
        total = sum(r["entries"] for r in g)
        if not total:
            continue
        states.append([html.escape(run_name), total] + [f"{sum(r[s] for r in g):,} ({sum(r[s] for r in g) * 100 / total:.1f}%)" for s in STATES]
                      + [f"{sum(r['section_정상'] for r in g)} / {sum(r['section_부분손상'] for r in g)} / {sum(r['section_못건짐'] for r in g)}"])
    parts.append("<h2>3. 엔트리 상태 (예측)</h2><p class='note'>원본의 엔트리 위치와 각 실행의 암호화 구간으로 계산한 값이다.</p>"
                 + table(["실행", "엔트리 수"] + list(STATES) + ["본문 section: 정상 / 부분손상 / 못 건짐"], states))

    # 4. 점검
    wrong = sum(r["wrong_chars"] for r in rows)
    risky = sum(1 for r in rows if r["ranges_result"] == "위험")
    checks = [["추출한 본문 중 원본과 다른 글자", f"{wrong:,}자", "통과" if wrong == 0 else "<b>확인 필요</b>"],
              ["실제 암호화 구간을 놓친 문서 (구간: 위험)", f"{risky}개", "통과" if risky == 0 else "<b>확인 필요</b>"]]
    for name, ok, line in tests:
        checks.append([html.escape(name), html.escape(line), "통과" if ok else ("<b>실패</b>" if ok is False else "생략")])
    parts.append("<h2>4. 점검</h2>" + table(["항목", "결과", "판정"], checks))

    # 5. 문서별
    docs = []
    for r in sorted(rows, key=lambda r: (r["run"], r["file"])):
        found = FAMILY_NAMES.get(r["family_found"], r["family_found"])
        docs.append([html.escape(r["file"]), html.escape(r["run"]), f"{r['size']:,}",
                     html.escape(found) + ("" if r["family_ok"] else " <b>(오답)</b>"), html.escape(str(r["mode_found"])),
                     r["ranges_result"], "예" if r["full"] else "-", r["entries"]] + [r[s] for s in STATES]
                    + [pct(r["normal_rate"]), f"{r['text_chars']:,}", pct(r["text_intact_only"]), pct(r["text_proposed"]),
                       r["images"], pct(r["images_complete"]), f"{r['preview_chars']:,}"])
    parts.append("<h2>5. 문서별 결과</h2><p class='note'>열 제목을 누르면 정렬된다.</p>"
                 + table(["문서", "실행", "크기(B)", "판별", "모드", "구간", "전체 암호화", "엔트리"] + list(STATES)
                         + ["정상 비율", "본문 글자 수", "본문: 온전한 것만", "본문: 제안 방식", "이미지 수", "이미지 복구율", "미리보기 글자"], docs, sortable=True))

    style = """
    body{font-family:'Malgun Gothic','Apple SD Gothic Neo',sans-serif;margin:32px auto;max-width:1300px;padding:0 20px;color:#222;line-height:1.5}
    h3{font-size:15px;margin-top:22px} .sub{color:#777;font-size:12px;font-weight:normal}
    .bar{display:inline-block;width:120px;height:10px;background:#eee;margin-right:8px;vertical-align:middle}
    .bar span{display:block;height:100%;background:#3b7dd8} .barnum{display:inline-block;min-width:46px}
    h1{font-size:22px;margin-bottom:4px} h2{font-size:17px;margin-top:34px;border-bottom:1px solid #ccc;padding-bottom:4px}
    .note{color:#666;font-size:13px;margin:6px 0 10px} .meta{color:#666;font-size:13px}
    table{border-collapse:collapse;width:100%;font-size:13px} th,td{border:1px solid #ddd;padding:5px 8px;text-align:right}
    th{background:#f3f3f3;position:sticky;top:0} td:first-child,th:first-child{text-align:left}
    table.sortable th{cursor:pointer} tbody tr:nth-child(even){background:#fafafa}
    """
    script = """
    document.querySelectorAll('table.sortable th').forEach(function(th, col){
      var asc = true;
      th.addEventListener('click', function(){
        var body = th.closest('table').tBodies[0];
        var rows = Array.from(body.rows);
        var num = function(t){ var v = parseFloat(t.replace(/[,%]/g,'')); return isNaN(v) ? null : v; };
        rows.sort(function(a, b){
          var x = a.cells[col].textContent, y = b.cells[col].textContent, nx = num(x), ny = num(y);
          var c = (nx !== null && ny !== null) ? nx - ny : x.localeCompare(y, 'ko');
          return asc ? c : -c;
        });
        asc = !asc;
        rows.forEach(function(r){ body.appendChild(r); });
      });
    });
    """
    return (f"<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'><title>HWPX-Recovery 실험 결과</title><style>{style}</style></head><body>"
            f"<h1>HWPX-Recovery 실험 결과</h1>"
            f"<p class='meta'>{datetime.now():%Y-%m-%d %H:%M} 생성 · 원본 {len({r['file'] for r in rows})}개 · 피해 문서 {len(rows)}개 · {seconds:.0f}초 걸림 · "
            f"피해 문서는 시뮬레이터로 만든 것이며 실제 랜섬웨어 피해 파일이 아님 (암호문은 AES-256-CBC/CTR 로 생성)</p>"
            + "".join(parts) + f"<script>{script}</script></body></html>")


def main():
    argv = sys.argv[1:]
    args = set(argv)
    started = time.perf_counter()
    wanted = argv[argv.index("--runs") + 1].split(",") if "--runs" in argv and argv.index("--runs") + 1 < len(argv) else None
    runs = [run for run in simulator.RUNS if wanted is None or run[0] in wanted]
    if not runs:
        print(f"없는 실행 이름입니다. 가능: {', '.join(run[0] for run in simulator.RUNS)}")
        return 1

    originals = sorted(ORIGINALS.glob("*.hwpx"))
    if not originals:
        print(f"원본이 없습니다. HWPX 파일을 여기에 넣으세요: {ORIGINALS}")
        return 1
    print("[1/6] 시뮬레이터로 피해 문서 만들기")
    for run in runs:
        if "--fresh" in args or not list(simulator.run_dir(run[0]).glob("*.hwpx")):
            if not simulator.make_run(run, originals, quiet=True):
                return 1
        else:
            print(f"[{run[0]}] 피해 문서가 이미 있음 (새로 만들려면 --fresh)")

    print("[2/6] 예측, 판별, 판정, 추출, 채점")
    rows = collect(runs)
    if not rows:
        print("피해 문서가 없습니다.")
        return 1

    if "--no-patterns" in args:
        print("[3/6] 패밀리별 비교 생략")
        prows, perrors = [], {}
    else:
        print("[3/6] 패밀리별 복구 상한 예측")
        prows, perrors = collect_patterns()

    if "--no-engine" in args:
        print("[4/6] 복합 복구 평가 생략")
        engine_html = ""
    else:
        print("[4/6] 복합 복구 평가 (목차 + DEFLATE 부분 복구 + 재조립)")
        engine_html = engine_section(runs, run_engine(runs))

    if "--no-tests" in args:
        print("[5/6] 테스트 생략")
        tests = [(name, None, "실행하지 않음") for name in TESTS]
    else:
        print("[5/6] 테스트 실행")
        tests = run_tests()

    print("[6/6] 결과 파일 쓰기")
    out_dir = ROOT / "results"
    out_dir.mkdir(exist_ok=True)
    with (out_dir / "report.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    if prows:
        fields = ["label", "pattern", "params"] + [k for k in prows[0] if k not in ("label", "pattern", "params")]
        with (out_dir / "patterns.csv").open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(prows)
    report = out_dir / "report.html"
    report.write_text(build_html(rows, tests, time.perf_counter() - started, prows, perrors, runs, engine_html),
                      encoding="utf-8")
    print(f"  → {report}")
    print(f"  → {out_dir / 'report.csv'}")
    if prows:
        print(f"  → {out_dir / 'patterns.csv'}")
    if engine_html:
        print(f"  → {ENGINE_DIR}")
    if "--no-open" not in args:
        webbrowser.open(report.as_uri())
    return 0


if __name__ == "__main__":
    sys.exit(main())