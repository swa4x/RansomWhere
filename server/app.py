import subprocess, sys, threading, uuid
from pathlib import Path
from fastapi import FastAPI, UploadFile, HTTPException
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parent.parent
JOBS = ROOT / "jobs"
app = FastAPI()
jobs = {}

def pipeline(src: Path, out: Path):
    """파일 하나에 대해 순서대로 실행할 명령들. 실제 스크립트에 맞게 수정."""
    py = sys.executable
    return [
        [py, str(ROOT / "step1_analyze.py"), str(src), "--out", str(out)],
        [py, str(ROOT / "step2_recover.py"), str(src), "--out", str(out)],
        [py, str(ROOT / "step3_report.py"),  str(out)],
    ]

def run_job(job_id: str):
    job = jobs[job_id]
    for item in job["files"]:
        item["status"] = "running"
        src = JOBS / job_id / "input" / item["stored"]
        out = JOBS / job_id / "output" / src.stem
        out.mkdir(parents=True, exist_ok=True)
        try:
            for cmd in pipeline(src, out):
                subprocess.run(cmd, check=True, timeout=300,
                               capture_output=True, cwd=ROOT)
            for p in out.rglob("*.txt"):
                body = p.read_text(encoding="utf-8", errors="replace")
                if p.name.endswith("__text.txt"):     item["text"] = body
                elif p.name.endswith("_preview.txt"): item["preview"] = body
                elif p.name.endswith("report.txt"):   item["report"] = body
            item["status"] = "done"
        except subprocess.CalledProcessError as e:
            item["status"] = "failed"
            item["error"] = e.stderr.decode(errors="replace")[-500:]
        except subprocess.TimeoutExpired:
            item["status"] = "failed"
            item["error"] = "시간 초과"
        job["done"] += 1

@app.post("/api/jobs")
async def create_job(files: list[UploadFile]):
    job_id = uuid.uuid4().hex
    indir = JOBS / job_id / "input"
    indir.mkdir(parents=True)
    items = []
    for i, f in enumerate(files):
        if not (f.filename or "").lower().endswith(".hwpx"):
            continue
        stored = f"{i:03d}.hwpx"          # 원본 이름을 경로에 쓰지 않음
        (indir / stored).write_bytes(await f.read())
        items.append({"name": f.filename, "stored": stored, "status": "queued"})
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
    return {k: f.get(k) for k in ("name", "status", "report", "text", "preview", "error")}

def _404():
    raise HTTPException(404, "없는 작업입니다")

# API 뒤에 등록해야 /api 경로를 가리지 않음
app.mount("/", StaticFiles(directory=ROOT / "docs", html=True))
