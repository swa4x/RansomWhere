"""
run_all.py — 전체 실험을 한 번에 돌리고 결과를 파일 하나로 모은다

    1) 피해 문서가 없으면 시뮬레이터로 만든다 (--fresh 를 주면 항상 새로 만든다)
    2) 원본마다 감염 결과를 예측한다          (ceiling.py 의 계산)
    3) 피해 문서마다 판정·추출·채점을 한다     (evaluate.py 의 계산)
    4) 테스트 세 개를 돌린다                   (--no-tests 로 생략)
    5) results/report.html 과 results/report.csv 를 쓴다

report.html 은 브라우저에서 바로 열리는 한 장짜리 결과 문서다. 표의 제목을 누르면 그 열로 정렬된다.

실행:
    python run_all.py
    python run_all.py --fresh        피해 문서를 새로 만들고 시작
    python run_all.py --no-tests     테스트 생략 (빠름)
    python run_all.py --no-open      끝난 뒤 브라우저를 열지 않음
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
import simulator                      # noqa: E402
from ceiling import predict           # noqa: E402
from evaluate import evaluate_one     # noqa: E402

ORIGINALS = ROOT / "dataset" / "originals"
VICTIMS = ROOT / "dataset" / "sim_medusa_v4"
TESTS = ("test_detector.py", "test_footer.py", "test_extractor.py")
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


def collect():
    """문서마다 예측(원본)과 채점(피해 문서)을 합친 행"""
    rows = []
    victims = sorted(VICTIMS.glob("*.hwpx"))
    for index, victim in enumerate(victims, 1):
        scored = evaluate_one(victim)
        original_name = victim.stem[:-len("_medusa")] + ".hwpx" if victim.stem.endswith("_medusa") else victim.name
        predicted = predict(ORIGINALS / original_name)
        row = {"file": original_name, "size": predicted["size"], "interval": predicted["interval"],
               "entries": predicted["entries"]}
        row.update({state: predicted[state] for state in STATES})
        row.update({
            "normal_rate": predicted["normal_rate"], "ceiling_rate": predicted["ceiling_rate"],
            "section_정상": predicted["section_정상"], "section_부분손상": predicted["section_부분손상"],
            "section_못건짐": predicted["section_못건짐"],
            "text_chars": scored["text_chars"],
            "text_standard_zip": scored["text_standard_zip"], "text_intact_only": scored["text_intact_only"],
            "text_proposed": scored["text_proposed"], "wrong_chars": scored["wrong_chars"],
            "entries_complete": scored["entries_complete"],
            "images": scored["images"], "images_complete": scored["images_complete"],
            "preview_chars": scored["preview_chars"],
        })
        rows.append(row)
        if index % 20 == 0 or index == len(victims):
            print(f"  처리 {index}/{len(victims)}")
    return rows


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


def build_html(rows, tests, seconds):
    intervals = sorted({r["interval"] for r in rows})
    parts = []

    # 1. 간격별 요약
    summary = []
    for interval in intervals:
        g = [r for r in rows if r["interval"] == interval]
        no_text = [r for r in g if r["text_chars"] and not r["text_proposed"]]
        summary.append([
            f"I={interval}", len(g), pct(mean([r["normal_rate"] for r in g])), pct(mean([r["ceiling_rate"] for r in g])),
            pct(mean([r["text_standard_zip"] for r in g])), pct(mean([r["text_intact_only"] for r in g])),
            f"<b>{pct(mean([r['text_proposed'] for r in g]))}</b>", pct(mean([r["images_complete"] for r in g])),
            f"{len(no_text)}개 (그중 미리보기 있음 {sum(1 for r in no_text if r['preview_chars'])}개)",
        ])
    parts.append("<h2>1. 간격별 요약</h2><p class='note'>비율은 문서별 값의 평균이다. 정상 비율과 복구 상한은 원본만으로 예측한 값이고, 나머지는 피해 문서에서 실제로 건진 결과다.</p>"
                 + table(["간격", "문서 수", "정상 비율", "복구 상한 (정상+부분손상)", "본문 복원율: 일반 ZIP", "본문 복원율: 온전한 엔트리만",
                          "본문 복원율: 제안 방식", "이미지 복구율", "본문을 못 얻은 문서"], summary))

    # 2. 엔트리 상태 합계
    states = []
    for interval in intervals:
        g = [r for r in rows if r["interval"] == interval]
        total = sum(r["entries"] for r in g)
        states.append([f"I={interval}", total] + [f"{sum(r[s] for r in g):,} ({sum(r[s] for r in g) * 100 / total:.1f}%)" for s in STATES]
                      + [f"{sum(r['section_정상'] for r in g)} / {sum(r['section_부분손상'] for r in g)} / {sum(r['section_못건짐'] for r in g)}"])
    total = sum(r["entries"] for r in rows)
    states.append(["전체", total] + [f"{sum(r[s] for r in rows):,} ({sum(r[s] for r in rows) * 100 / total:.1f}%)" for s in STATES]
                  + [f"{sum(r['section_정상'] for r in rows)} / {sum(r['section_부분손상'] for r in rows)} / {sum(r['section_못건짐'] for r in rows)}"])
    parts.append("<h2>2. 엔트리 상태</h2>" + table(["간격", "엔트리 수"] + list(STATES) + ["본문 section: 정상 / 부분손상 / 못 건짐"], states))

    # 3. 점검
    wrong = sum(r["wrong_chars"] for r in rows)
    checks = [["추출한 본문 중 원본과 다른 글자", f"{wrong:,}자", "통과" if wrong == 0 else "<b>확인 필요</b>"]]
    for name, ok, line in tests:
        checks.append([html.escape(name), html.escape(line), "통과" if ok else ("<b>실패</b>" if ok is False else "생략")])
    parts.append("<h2>3. 점검</h2>" + table(["항목", "결과", "판정"], checks))

    # 4. 문서별
    docs = []
    for r in sorted(rows, key=lambda r: (r["interval"], r["file"])):
        docs.append([html.escape(r["file"]), f"{r['size']:,}", r["interval"], r["entries"]] + [r[s] for s in STATES]
                    + [pct(r["normal_rate"]), f"{r['text_chars']:,}", pct(r["text_intact_only"]), pct(r["text_proposed"]),
                       r["images"], pct(r["images_complete"]), f"{r['preview_chars']:,}"])
    parts.append("<h2>4. 문서별 결과</h2><p class='note'>열 제목을 누르면 정렬된다.</p>"
                 + table(["문서", "크기(B)", "간격", "엔트리"] + list(STATES)
                         + ["정상 비율", "본문 글자 수", "본문: 온전한 것만", "본문: 제안 방식", "이미지 수", "이미지 복구율", "미리보기 글자"], docs, sortable=True))

    style = """
    body{font-family:'Malgun Gothic','Apple SD Gothic Neo',sans-serif;margin:32px auto;max-width:1300px;padding:0 20px;color:#222;line-height:1.5}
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
            f"<p class='meta'>{datetime.now():%Y-%m-%d %H:%M} 생성 · 문서 {len(rows)}개 · {seconds:.0f}초 걸림 · "
            f"피해 문서는 시뮬레이터로 만든 것이며 실제 랜섬웨어 피해 파일이 아님</p>"
            + "".join(parts) + f"<script>{script}</script></body></html>")


def main():
    args = set(sys.argv[1:])
    started = time.perf_counter()
    if "--fresh" in args or not list(VICTIMS.glob("*.hwpx")):
        print("[1/4] 시뮬레이터로 피해 문서 만들기")
        saved, sys.argv = sys.argv, sys.argv[:1]
        try:
            if simulator.main() != 0:
                return 1
        finally:
            sys.argv = saved
    else:
        print("[1/4] 피해 문서가 이미 있음 (새로 만들려면 --fresh)")

    print("[2/4] 예측, 판정, 추출, 채점")
    rows = collect()
    if not rows:
        print("피해 문서가 없습니다.")
        return 1

    if "--no-tests" in args:
        print("[3/4] 테스트 생략")
        tests = [(name, None, "실행하지 않음") for name in TESTS]
    else:
        print("[3/4] 테스트 실행")
        tests = run_tests()

    print("[4/4] 결과 파일 쓰기")
    out_dir = ROOT / "results"
    out_dir.mkdir(exist_ok=True)
    with (out_dir / "report.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    report = out_dir / "report.html"
    report.write_text(build_html(rows, tests, time.perf_counter() - started), encoding="utf-8")
    print(f"  → {report}")
    print(f"  → {out_dir / 'report.csv'}")
    if "--no-open" not in args:
        webbrowser.open(report.as_uri())
    return 0


if __name__ == "__main__":
    sys.exit(main())