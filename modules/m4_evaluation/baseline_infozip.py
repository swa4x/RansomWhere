"""
baseline_infozip.py — 일반 ZIP 복구 도구 기준선: Info-ZIP `zip -FF` (M4)

손상본을 임시 파일로 쓰고 `zip -FF <손상본> --out <결과>` 로 고친 뒤, 결과 ZIP 에서 본문 section 을 읽어 채점한다.
손상 조건과 채점은 evaluate_engine.py 와 같다. zip 명령이 없으면 '미측정' 으로 끝난다.

실행:  python3 modules/m4_evaluation/baseline_infozip.py --originals <폴더> --run rhysida,akira [--victims <폴더>]
출력:  results/evaluation/engine/infozip.csv
"""
import argparse
import csv
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "modules" / "m4_evaluation"))
import evaluate_family_deflate as F  # noqa: E402


def score(damaged, original_path, work):
    source, fixed = work / "in.zip", work / "out.zip"
    source.write_bytes(damaged)
    if fixed.exists():
        fixed.unlink()
    try:
        subprocess.run(["zip", "-FF", str(source), "--out", str(fixed)], input=b"y\n" * 4, capture_output=True, timeout=60)
    except subprocess.TimeoutExpired:
        pass
    truth, found, opened = [], [], 0
    with zipfile.ZipFile(original_path) as archive:
        names = sorted((n for n in archive.namelist() if F.SECTION.match(n)), key=lambda n: int(F.SECTION.match(n).group(1)))
        for name in names:
            truth += F.truth_elements(archive.read(name))
    if fixed.is_file():
        try:
            with zipfile.ZipFile(fixed) as archive:
                opened = 1
                for name in names:
                    try:
                        found += F.truth_elements(archive.read(name))
                    except Exception:
                        pass
        except Exception:
            pass
    total = sum(len(t) for t in truth)
    return opened, F.aligned_chars(found, truth) if total else 0, total


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--originals", required=True)
    parser.add_argument("--run", default="")
    parser.add_argument("--victims", default=None)
    args = parser.parse_args()
    out = ROOT / "results" / "evaluation" / "engine" / "infozip.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    if shutil.which("zip") is None:
        out.write_text("status\n미측정: zip 명령 없음\n", encoding="utf-8-sig")
        return 1
    originals = sorted(Path(args.originals).glob("*.hwpx"))
    rows = []
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        if args.victims:
            by_sha = {hashlib.sha256(p.read_bytes()).hexdigest(): p for p in originals}
            for victim in sorted(Path(args.victims).glob("*.hwpx")):
                label = Path(args.victims) / "labels" / f"{victim.stem}.json"
                if label.is_file():
                    meta = json.loads(label.read_text(encoding="utf-8"))
                    src = (by_sha.get(meta.get("source_sha256") or meta.get("original_sha256"))    # 팀 라벨은 original_*
                           or next((p for p in originals if p.name == meta.get("original_file")), None))
                    if src:
                        opened, matched, total = score(victim.read_bytes(), src, work)
                        rows.append({"run": Path(args.victims).name.replace("sim_", "", 1) + "_victims", "file": src.name, "size": src.stat().st_size,
                                     "opened": opened, "matched": matched, "truth_chars": total})
        for name, label, pattern, params, _ in F.RUNS:
            if name not in args.run.split(","):
                continue
            function = F.get_pattern(pattern)
            for path in originals:
                buffer = bytearray(path.read_bytes())
                for s, e in function(len(buffer), params):
                    buffer[s:e] = bytes([F.FILL]) * (e - s)
                opened, matched, total = score(bytes(buffer), path, work)
                rows.append({"run": name, "file": path.name, "size": len(buffer), "opened": opened,
                             "matched": matched, "truth_chars": total})
    with out.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    for run in sorted({r["run"] for r in rows}):
        sub = [r for r in rows if r["run"] == run and r["truth_chars"]]
        mean = sum(r["matched"] / r["truth_chars"] for r in sub) / len(sub)
        print(f"[zip -FF] {run}: 문서 {len(sub)}, 열린 결과 {sum(r['opened'] for r in sub)}, 본문 복구율 평균 {mean:.2%}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
