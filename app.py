"""
server/app.py — 웹 서버

1) 시뮬레이터 (M1):  정상 HWPX 업로드 → Medusa 규칙으로 손상 → 피해 HWPX 다운로드
2) 복구 (M2·M3):   피해 HWPX(또는 원본) 업로드 → 판정·추출 → report/text/preview 를 화면에 표시
   원본을 올리면 손상시킨 뒤 복구하고, 원본과 비교해 복원율(M4)까지 낸다.

모듈의 함수를 그대로 불러 쓴다. 복구·시뮬레이터 코드는 고치지 않는다.

실행 (저장소 루트에서):
    python -m uvicorn server.app:app --port 8000
"""
import importlib.util
import io
import sys
import threading
import urllib.parse
import uuid
import zipfile
from pathlib import Path

from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parent.parent
JOBS = ROOT / "jobs"

# 루트의 app.py 를 'hwpx_cli' 로 불러온다. 이때 common, m2_detector, m3_recovery 가 import 경로에 들어간다.
_spec = importlib.util.spec_from_file_location("hwpx_cli", ROOT / "app.py")
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)

for _folder in ("m1_simulator", "m4_evaluation"):
    sys.path.insert(0, str(ROOT / "modules" / _folder))
import simulator                      # noqa: E402  (M1) 원본 → 피해 문서
import evaluate as m4                 # noqa: E402  (M4) 채점 함수
from footer import read_footer        # noqa: E402

app = FastAPI()
jobs = {}        # 복구 작업
sims = {}        # 손상 작업 (다운로드용 피해 문서를 잠깐 메모리에 보관)


# ============================================================ 공통
def content_disposition(filename: str) -> str:
    """한글 파일 이름을 안전하게 담는 Content-Disposition 헤더 값."""
    ascii_name = filename.encode("ascii", "ignore").decode() or "download.hwpx"
    quoted = urllib.parse.quote(filename)
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quoted}"


def victim_name(name: str) -> str:
    stem = name[:-5] if name.lower().endswith(".hwpx") else name
    return f"{stem}_medusa.hwpx"


# ============================================================ 1. 시뮬레이터 (손상 + 다운로드)
@app.post("/api/simulate")
async def simulate(files: list[UploadFile]):
    """정상 HWPX 들을 손상시킨다. 피해 문서 바이트는 sim_id 아래에 잠깐 보관하고, 요약만 돌려준다."""
    sim_id = uuid.uuid4().hex
    results, store = [], []
    for number, upload in enumerate(files):
        name = upload.filename or f"{number}.hwpx"
        if not name.lower().endswith(".hwpx"):
            continue
        data = await upload.read()
        row = {"name": name, "out_name": victim_name(name)}
        try:
            if read_footer(data) is not None:
                raise ValueError("이미 Medusa 푸터가 있는 파일입니다 (원본만 손상할 수 있음).")
            if not zipfile.is_zipfile(io.BytesIO(data)):
                raise ValueError("HWPX(ZIP) 형식이 아닙니다.")
            victim, label = simulator.infect(data, simulator.BASE_SEED + number)
            ok = simulator.restore(victim, label) == data     # 시뮬레이터 자가 검증
            row.update({
                "status": "done",
                "original_size": label["original_size"],
                "victim_size": label["victim_size"],
                "interval": label["interval"],
                "encrypted_blocks": len(label["encrypted_blocks"]),
                "block_count": label["block_count"],
                "encrypted_percent": round(label["encrypted_bytes"] * 100 / max(1, label["original_size"]), 1),
                "self_check": ok,
            })
            store.append(victim)
        except Exception as error:
            row.update({"status": "failed", "error": f"{type(error).__name__}: {error}"})
            store.append(None)
        results.append(row)
    if not results:
        raise HTTPException(400, "hwpx 파일이 없습니다")
    sims[sim_id] = {"results": results, "bytes": store}
    return {"sim_id": sim_id, "files": results}


@app.get("/api/simulate/{sim_id}/all")
def download_all(sim_id: str):
    """손상된 문서 전부를 ZIP 하나로 내려받는다."""
    sim = sims.get(sim_id) or _404()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:
        for row, victim in zip(sim["results"], sim["bytes"]):
            if victim is not None:
                archive.writestr(row["out_name"], victim)
    if buffer.tell() == 0:
        raise HTTPException(404, "내려받을 피해 문서가 없습니다")
    return Response(buffer.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": content_disposition("sim_medusa.zip")})


@app.get("/api/simulate/{sim_id}/{index}")
def download_one(sim_id: str, index: int):
    """손상된 문서 하나를 내려받는다."""
    sim = sims.get(sim_id) or _404()
    if not 0 <= index < len(sim["bytes"]) or sim["bytes"][index] is None:
        _404()
    row, victim = sim["results"][index], sim["bytes"][index]
    return Response(victim, media_type="application/octet-stream",
                    headers={"Content-Disposition": content_disposition(row["out_name"])})


# ============================================================ 2. 복구 (앞서 만든 흐름)
def pct(part, whole):
    return f"{part * 100 / whole:.1f}%" if whole else "-"


def score(original, victim, result):
    """원본과 비교한 복원율 (evaluate.evaluate_one 과 같은 계산을 메모리에서)."""
    truth = {}
    with zipfile.ZipFile(io.BytesIO(original)) as archive:
        infos = [info for info in archive.infolist() if not info.is_dir()]
        for info in infos:
            if m4.SECTION.match(info.filename):
                truth[info.filename] = "\n".join(m4.section_text(archive.read(info)))
    total_chars = sum(len(text) for text in truth.values())
    total_images = sum(1 for info in infos if info.filename.lower().endswith(m4.IMAGE_EXT))

    matched = {"standard_zip": 0, "intact_only": 0, "proposed": 0}
    wrong = 0
    for item in result["items"]:
        if item["name"] not in truth:
            continue
        recovered = "\n".join(m4.section_text(item["payload"]))
        same = m4.common_prefix_length(recovered, truth[item["name"]])
        wrong += len(recovered) - same
        matched["proposed"] += same
        if item["status"] == "complete":
            matched["intact_only"] += same
    for name, recovered in m4.standard_zip_sections(victim).items():
        matched["standard_zip"] += m4.common_prefix_length(recovered, truth.get(name, ""))

    complete = [item for item in result["items"] if item["status"] == "complete"]
    images_ok = sum(1 for item in complete if item["name"].lower().endswith(m4.IMAGE_EXT))
    return {"text_chars": total_chars, "matched": matched, "wrong_chars": wrong,
            "entries": len(infos), "entries_complete": len(complete),
            "images": total_images, "images_complete": images_ok}


def score_lines(s):
    chars, m = s["text_chars"], s["matched"]
    return [
        "[채점]  원본과 비교한 복원율",
        f"  본문 복원율    일반 ZIP {pct(m['standard_zip'], chars)} / 온전한 엔트리만 {pct(m['intact_only'], chars)} / "
        f"제안 방식 {pct(m['proposed'], chars)}   (원본 본문 {chars:,}자 중 {m['proposed']:,}자)",
        f"  엔트리 복구율  {pct(s['entries_complete'], s['entries'])}   (온전히 건진 {s['entries_complete']}개 / 원본 {s['entries']}개)",
        f"  이미지 복구율  {pct(s['images_complete'], s['images'])}   (온전히 건진 {s['images_complete']}개 / 원본 {s['images']}개)",
        f"  원본과 다른 글자  {s['wrong_chars']:,}자 (0 이어야 함)",
    ]


def recover(src: Path, name: str, number: int):
    uploaded = src.read_bytes()
    head, original = [], None
    if read_footer(uploaded) is None:
        if not zipfile.is_zipfile(io.BytesIO(uploaded)):
            raise ValueError("HWPX(ZIP) 형식이 아니고 Medusa 푸터도 없어서 처리할 수 없습니다.")
        original = uploaded
        victim, label = simulator.infect(original, simulator.BASE_SEED + number)
        share = label["encrypted_bytes"] * 100 / max(1, label["original_size"])
        head.append(f"[손상]  시뮬레이터: 원본 {label['original_size']:,} B → 피해 문서 {label['victim_size']:,} B, "
                    f"블록 {label['block_count']}개 중 {len(label['encrypted_blocks'])}개 암호화 ({share:.1f}%)")
    else:
        victim = uploaded
        head.append("[손상]  이미 Medusa 푸터가 있는 파일: 손상 단계를 건너뜀 (원본이 없어 채점도 생략)")

    result = cli.extract(victim)
    lines = cli.build_report(Path(Path(name).name), result)
    metrics = None
    if original is not None:
        metrics = score(original, victim, result)
        head += [""] + score_lines(metrics)
    lines[1:1] = head + [""]
    return {"report": "\n".join(lines),
            "text": "\n".join(result["text"]) or None,
            "preview": result["preview"], "metrics": metrics}


def run_job(job_id: str):
    job = jobs[job_id]
    for number, item in enumerate(job["files"]):
        item["status"] = "running"
        src = JOBS / job_id / item["stored"]
        try:
            item.update(recover(src, item["name"], number))
            item["status"] = "done"
        except Exception as error:
            item["status"] = "failed"
            item["error"] = f"{type(error).__name__}: {error}"
        finally:
            src.unlink(missing_ok=True)
            job["done"] += 1


@app.post("/api/jobs")
async def create_job(files: list[UploadFile]):
    job_id = uuid.uuid4().hex
    folder = JOBS / job_id
    folder.mkdir(parents=True)
    items = []
    for index, upload in enumerate(files):
        if not (upload.filename or "").lower().endswith(".hwpx"):
            continue
        stored = f"{index:03d}.hwpx"
        (folder / stored).write_bytes(await upload.read())
        items.append({"name": upload.filename, "stored": stored, "status": "queued"})
    if not items:
        raise HTTPException(400, "hwpx 파일이 없습니다")
    jobs[job_id] = {"files": items, "done": 0}
    threading.Thread(target=run_job, args=(job_id,), daemon=True).start()
    return {"job_id": job_id, "total": len(items)}


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    job = jobs.get(job_id) or _404()
    return {"done": job["done"], "total": len(job["files"]),
            "files": [{"name": f["name"], "status": f["status"]} for f in job["files"]]}


@app.get("/api/jobs/{job_id}/files/{index}")
def file_result(job_id: str, index: int):
    job = jobs.get(job_id) or _404()
    if not 0 <= index < len(job["files"]):
        _404()
    f = job["files"][index]
    return {k: f.get(k) for k in ("name", "status", "report", "text", "preview", "metrics", "error")}


def _404():
    raise HTTPException(404, "없는 작업입니다")


# API 뒤에 등록해야 /api 경로를 가리지 않는다
app.mount("/", StaticFiles(directory=ROOT / "docs", html=True))
