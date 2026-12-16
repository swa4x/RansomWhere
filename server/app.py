"""
server/app.py — 웹 서버

이 파일의 자리는 server/app.py 다. 저장소 루트의 app.py 는 명령줄 도구이고 이 서버가 그것을 불러 쓴다.
(루트 app.py 를 이 파일로 덮어쓰면 서버도 도구도 동작하지 않는다.)

1) 시뮬레이터 (M1):  정상 HWPX 업로드 → 고른 패밀리의 규칙으로 손상 → 피해 HWPX 다운로드
2) 복구 (M2·M3):   피해 HWPX(또는 원본) 업로드 → 패밀리 판별·판정·추출 → report/text/preview 를 화면에 표시
   원본을 올리면 손상시킨 뒤 복구하고, 원본과 비교해 복원율(M4)까지 낸다.
   파일마다 정보 칸(info)도 함께 돌려준다: 랜섬웨어 계열, 파일 확장자, 암호화 방식, 간헐 암호화 여부(O/X), MD5·SHA1·SHA256.
   그 밖에 화면이 쓰는 값: map(암호화 구간 지도), entries·lost(엔트리 판정표), evidence(판별 근거), rules(규칙의 출처와 가정),
   recovery(복구량 요약과 건진 이미지), metrics(복원율), rebuild(재조립한 새 HWPX. app.py --rebuild 와 같은 함수).

건진 이미지와 재조립 결과는 jobs/<작업>/ 아래에 파일로 둔다. 이 폴더는 서버가 시작할 때 비운다 (작업 목록이 메모리에만 있어서
서버를 다시 켜면 이전 파일을 찾을 길이 없다).

패밀리: 올린 파일이 피해 문서인지는 common/identify.py 가 정한다 (Medusa, Royal, Rhysida, BlackCat, Agenda,
        Akira, Play, HYFLOCK, DarkSide, BlackMatter, LockBit 2.0). 손상에 쓸 패밀리는 주소 뒤에 ?run=이름 으로
        고른다 (simulator.RUNS 의 이름. 예: /api/simulate?run=akira). 안 주면 medusa_v4.

모듈의 함수를 그대로 불러 쓴다. 복구·시뮬레이터 코드는 고치지 않는다.

준비:  pip install fastapi uvicorn python-multipart
실행 (저장소 루트에서):
    python -m uvicorn server.app:app --port 8000
"""
import hashlib
import importlib.util
import io
import re
import shutil
import sys
import threading
import urllib.parse
import uuid
import zipfile
from pathlib import Path

from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parent.parent
JOBS = ROOT / "jobs"

# 루트의 app.py 를 'hwpx_cli' 로 불러온다. 이때 common, m2_detector, m3_recovery 가 import 경로에 들어간다.
_spec = importlib.util.spec_from_file_location("hwpx_cli", ROOT / "app.py")
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)
if not hasattr(cli, "extract") or not hasattr(cli, "build_report"):
    raise RuntimeError("저장소 루트의 app.py 가 명령줄 도구가 아닙니다. 루트 app.py 를 main 브랜치의 것으로 되돌리고, "
                       "이 서버 파일은 server/app.py 에 두세요.")

for _folder in ("m1_simulator", "m4_evaluation"):
    sys.path.insert(0, str(ROOT / "modules" / _folder))
import simulator                      # noqa: E402  (M1) 원본 → 피해 문서
import evaluate as m4                 # noqa: E402  (M4) 채점 함수
from identify import identify, FAMILY_NAMES   # noqa: E402  피해 문서인지, 어느 패밀리인지
import patterns                       # noqa: E402  패밀리별 규칙의 출처(SOURCES)와 가정(ASSUMED)
import recover_document               # noqa: E402  (M3) 복합 복구 + 재조립. app.py --rebuild 가 쓰는 것과 같다

RUNS = {run[0]: run for run in simulator.RUNS}            # 이름 → (이름, 패밀리, 패턴, 설정)
DEFAULT_RUN = "medusa_v4"

shutil.rmtree(JOBS, ignore_errors=True)   # 이전 실행이 남긴 이미지·재조립 파일 (서버가 만든 것만 들어 있는 폴더)

app = FastAPI()
jobs = {}        # 복구 작업
sims = {}        # 손상 작업 (다운로드용 피해 문서를 잠깐 메모리에 보관)


# ============================================================ 공통
def content_disposition(filename: str) -> str:
    """한글 파일 이름을 안전하게 담는 Content-Disposition 헤더 값."""
    ascii_name = filename.encode("ascii", "ignore").decode() or "download.hwpx"
    quoted = urllib.parse.quote(filename)
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quoted}"


def victim_name(name: str, family: str = "medusa") -> str:
    stem = name[:-5] if name.lower().endswith(".hwpx") else name
    return f"{stem}_{family}.hwpx"


def pick_run(run: str):
    if run not in RUNS:
        raise HTTPException(400, f"모르는 실행 이름: {run} (쓸 수 있는 이름: {', '.join(RUNS)})")
    return RUNS[run]


def damage(original: bytes, run, seed: int):
    """원본 → (피해 문서, 라벨, 자가 검증 통과 여부). Medusa 는 지금까지의 함수를 그대로 쓴다."""
    _, family, pattern, params = run
    if family == "medusa":
        victim, label = simulator.infect(original, seed)
        return victim, label, simulator.restore(victim, label) == original
    victim, label = simulator.infect_family(original, family, pattern, params, seed)
    return victim, label, simulator.restore_family(victim, label, pattern, params) == original


def already_damaged(data: bytes):
    """피해 문서면 패밀리 이름, 정상 ZIP 이면 None"""
    info = identify(data)
    return None if info is None else FAMILY_NAMES.get(info["family"], info["family"])


# ============================================================ 파일 정보 (대시보드의 정보 칸)
# 실제 패밀리가 쓰는 암호: (대칭 암호, 키를 감싸는 방법).
# 피해 문서만 보고는 알 수 없다 (키 없이는 어떤 암호의 암호문인지 구별되지 않는다). 그래서 판별한 패밀리로 이 표를 찾아 보여 준다.
# 값은 modules/patterns/<패밀리>.py 의 PAD_TO·FOOTER_SIZE 주석과 simulator.py 의 Medusa 설명에서 옮겼다.
# 패밀리를 더하면 여기에도 한 줄 넣는다. 없으면 화면에 '자료 없음'으로 나온다.
CIPHERS = {
    "medusa": ("AES-256-CBC", "RSA 로 감싼 키 256 B"),
    "royal": ("AES-256-CBC (16 의 배수까지 0 채움)", "RSA 로 감싼 키·IV 512 B"),
    "rhysida": ("AES-256-CTR", "RSA 로 감싼 키 512 B, IV 512 B"),
    "blackcat": ("AES-128-CTR 또는 ChaCha20", "RSA-2048"),
    "agenda": ("AES-256-CTR 또는 ChaCha20", "RSA-4096 OAEP"),
    "akira": ("ChaCha 계열 스트림 암호", "RSA 로 감싼 키 512 B"),
    "play": ("AES-GCM 또는 AES-CBC (자료마다 다름)", "암호화된 대칭키 1024 B"),
    "hyflock": ("AES 카운터 모드", "RSA 로 감싼 키 512 B"),
    "lockbit": ("AES (CBC 로 가정)", "푸터 512 B 안에 암호화되어 있음"),
    "darkside": ("Salsa20", "RSA-1024"),
    "blackmatter": ("Salsa20 (초기) / ChaCha20 변형 (v2.0)", "RSA-1024"),
}
ZIP_HEAD = b"PK\x03\x04"


def is_hwpx_name(name: str) -> bool:
    """보고서.hwpx 와, 랜섬웨어가 확장자를 덧붙인 보고서.hwpx.akira 를 모두 받는다."""
    lower = (name or "").lower()
    return lower.endswith(".hwpx") or ".hwpx." in lower


def extensions(name: str):
    """파일 이름 → (확장자, .hwpx 뒤에 덧붙은 확장자 또는 None).  보고서.hwpx.akira → (".akira", ".akira")"""
    name = Path(name).name
    marker = name.lower().rfind(".hwpx.")
    appended = name[marker + 5:] if marker != -1 else None
    return (Path(name).suffix or "(없음)"), appended


def digests(data: bytes):
    return {"md5": hashlib.md5(data).hexdigest(), "sha1": hashlib.sha1(data).hexdigest(),
            "sha256": hashlib.sha256(data).hexdigest()}


def intermittent(info):
    """판별 결과 → (O/X/?/-, 설명, 암호화 비율 %).  O: 파일의 일부만 암호화됨, X: 전체가 암호화됨, ?: 구간을 몰라 알 수 없음"""
    if info is None:
        return "-", "감염 흔적 없음", None
    if info["ranges"] is None:
        return "?", "암호화 구간을 알 수 없어 판단하지 못함", None
    size = info["original_size"] or info["content_end"] or 0
    ranges = [(start, min(end, size)) for start, end in info["ranges"] if start < size]
    encrypted = sum(end - start for start, end in ranges)
    if info["full"] or (size and encrypted >= size):
        return "X", f"전체 암호화 ({size:,} B)", 100.0
    percent = round(encrypted * 100 / size, 1) if size else 0.0
    return "O", f"구간 {len(ranges)}개, {encrypted:,} B / {size:,} B ({percent}%)", percent


def file_info(name, uploaded, victim, result, label=None, run=None):
    """화면의 정보 칸. label 이 있으면 원본을 올려 시뮬레이터가 손상시킨 경우다."""
    info = result["judged"]["footer"]                        # identify 결과. 감염이 아니면 None
    extension, appended = extensions(name)
    mark, reason, percent = intermittent(info)
    if info is None:
        family_id, family, variant, confidence = None, "감염 흔적 없음", "", ""
    else:
        family_id, variant, confidence = info["family"], info["variant"], info["confidence"]
        family = FAMILY_NAMES.get(family_id, family_id) + (f" {variant}" if variant else "")
    # 원본을 올려 시뮬레이터가 손상시킨 경우에는 어떤 계열의 규칙을 썼는지 안다.
    # 판별이 계열이나 구간을 정하지 못했을 때만 그 값(라벨)으로 빈칸을 채우고, 채웠다는 것을 함께 적는다.
    simulated_id = RUNS[run][1] if label else None
    if label and mark == "?":
        whole = label["encrypted_bytes"] >= label["original_size"]
        percent = round(label["encrypted_bytes"] * 100 / max(1, label["original_size"]), 1)
        mark = "X" if whole else "O"
        reason = (f"판별은 구간을 정하지 못함. 시뮬레이터 라벨 기준: {label['encrypted_bytes']:,} B / "
                  f"{label['original_size']:,} B ({percent}%)")
    known = family_id if family_id in CIPHERS else simulated_id
    cipher, key_wrap = CIPHERS.get(known, ("자료 없음", ""))
    return {
        "family": family, "family_id": family_id, "variant": variant, "confidence": confidence,
        "note": info["note"] if info else "",
        "extension": extension, "appended_extension": appended,
        "zip_signature": victim[:4] == ZIP_HEAD,             # 파일 맨 앞의 ZIP 표시가 남아 있는가
        "size": len(uploaded),
        "encryption": {
            "cipher": cipher, "key_wrap": key_wrap,          # 패밀리의 알려진 암호 (파일에서 읽은 값이 아님)
            "mode": info["mode"] if info else "",            # 파일에서 판별한 모드 (예: I=4, -ep 50)
            "pattern": info["pattern"] if info else None,    # 구간을 계산한 패턴 함수 (modules/patterns)
            "simulated_cipher": (label.get("cipher", "AES-256-CBC") if label else None),   # 시뮬레이터가 실제로 쓴 암호
        },
        "intermittent": mark, "intermittent_reason": reason, "encrypted_percent": percent,
        "hashes": digests(uploaded),                         # 올린 파일의 해시
        "simulated": label is not None, "run": run if label else None,
        "simulated_family": FAMILY_NAMES.get(simulated_id, simulated_id) if label else None,   # 시뮬레이터가 쓴 계열
        "victim_hashes": digests(victim) if label else None, # 시뮬레이터가 만든 피해 문서의 해시
    }


def info_lines(i):
    """정보 칸을 리포트 글에도 넣는다 (REPORT 탭만 봐도 보이도록)."""
    family = i["family"] + (f" ({i['confidence']})" if i["confidence"] else "")
    if i["simulated"]:
        family += f"   ← 판별 결과. 시뮬레이터가 쓴 계열: {i['simulated_family']} ({i['run']})"
    extension = i["extension"] + (f"  (.hwpx 뒤에 덧붙음: {i['appended_extension']})" if i["appended_extension"] else "")
    e = i["encryption"]
    method = e["cipher"] + (f" + {e['key_wrap']}" if e["key_wrap"] else "")
    lines = ["[정보]",
             f"  랜섬웨어 계열  {family}",
             f"  파일 확장자    {extension}",
             f"  암호화 방식    {method}  (계열의 알려진 방식. 파일에서 읽은 값 아님)"]
    if e["mode"]:
        lines.append(f"                 모드 {e['mode']}" + (f", 패턴 {e['pattern']}" if e["pattern"] else ""))
    if e["simulated_cipher"]:
        lines.append(f"                 이 파일은 시뮬레이터가 {e['simulated_cipher']} 로 만든 암호문")
    lines.append(f"  간헐 암호화    {i['intermittent']}  ({i['intermittent_reason']})")
    target = "올린 원본" if i["simulated"] else "올린 파일"
    lines += [f"  MD5            {i['hashes']['md5']}  ({target})",
              f"  SHA1           {i['hashes']['sha1']}",
              f"  SHA256         {i['hashes']['sha256']}"]
    if i["victim_hashes"]:
        lines += [f"  피해 문서 MD5     {i['victim_hashes']['md5']}",
                  f"  피해 문서 SHA1    {i['victim_hashes']['sha1']}",
                  f"  피해 문서 SHA256  {i['victim_hashes']['sha256']}"]
    return lines


@app.get("/api/runs")
def list_runs():
    """원본을 손상시킬 때 고를 수 있는 실행 이름 (화면의 선택 상자용)."""
    return {"default": DEFAULT_RUN,
            "runs": [{"name": name, "family": FAMILY_NAMES.get(run[1], run[1]), "pattern": run[2]}
                     for name, run in RUNS.items()]}


# ============================================================ 1. 시뮬레이터 (손상 + 다운로드)
@app.post("/api/simulate")
async def simulate(files: list[UploadFile], run: str = DEFAULT_RUN):
    """정상 HWPX 들을 손상시킨다. 피해 문서 바이트는 sim_id 아래에 잠깐 보관하고, 요약만 돌려준다."""
    chosen = pick_run(run)
    family = chosen[1]
    sim_id = uuid.uuid4().hex
    results, store = [], []
    for number, upload in enumerate(files):
        name = upload.filename or f"{number}.hwpx"
        if not name.lower().endswith(".hwpx"):
            continue
        data = await upload.read()
        row = {"name": name, "out_name": victim_name(name, family), "family": family, "run": run}
        try:
            if not zipfile.is_zipfile(io.BytesIO(data)):
                raise ValueError("HWPX(ZIP) 형식이 아닙니다 (이미 암호화된 파일일 수 있음. 원본만 손상할 수 있음).")
            found = already_damaged(data)
            if found is not None:
                raise ValueError(f"이미 암호화된 파일입니다 ({found}). 원본만 손상할 수 있음.")
            victim, label, ok = damage(data, chosen, simulator.BASE_SEED + number)     # ok: 시뮬레이터 자가 검증
            row.update({
                "status": "done",
                "original_size": label["original_size"],
                "victim_size": label["victim_size"],
                # 화면의 '간격', '암호화 블록 / 전체' 칸. Medusa 가 아니면 간격 대신 패턴 이름, 블록 대신 구간 수를 준다
                "interval": label["interval"] if family == "medusa" else label["pattern"],
                "encrypted_blocks": len(label["encrypted_blocks"]) if family == "medusa" else len(label["encrypted_ranges"]),
                "block_count": label["block_count"] if family == "medusa" else "구간",
                "encrypted_percent": round(label["encrypted_bytes"] * 100 / max(1, label["original_size"]), 1),
                "self_check": ok,
                "intermittent": "X" if label["encrypted_bytes"] >= label["original_size"] else "O",
                "cipher": label.get("cipher", "AES-256-CBC"),          # 시뮬레이터가 쓴 암호
                "original_hashes": digests(data),
                "hashes": digests(victim),                             # 피해 문서의 해시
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
                    headers={"Content-Disposition": content_disposition("sim_victims.zip")})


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


# ------------------------------------------------------------ 화면용 자료 (판정·추출 결과를 그대로 옮긴다)
USABLE = ("정상", "부분손상")


def map_data(victim, judged):
    """암호화 구간 지도: 파일 전체에서 암호화 구간, 엔트리, 목차, 푸터가 어디에 있는가. 위치는 피해 문서 기준 바이트."""
    info = judged["footer"]
    content_end = info["content_end"] if info and info["content_end"] is not None else len(victim)
    entries = [{"name": e["name"], "start": e["header_offset"], "data": e["data_offset"],
                "end": e["data_offset"] + e["compressed_size"], "state": e["state"], "from_directory": False}
               for e in judged["entries"]]
    entries += [{"name": e["name"], "start": e["header_offset"], "data": e["data_offset"],
                 "end": e["next_offset"], "state": e["state"], "from_directory": True}
                for e in judged["headerless"]]
    directory = judged["directory"]
    return {"file_size": len(victim), "content_end": content_end,
            "ranges": [list(r) for r in info["ranges"]] if info and info["ranges"] is not None else None,
            "entries": sorted(entries, key=lambda e: e["start"]),
            "directory": [directory["start"], directory["end"]] if directory else None}


def entry_data(result):
    """엔트리 판정표와 '잃은 것' 목록.
    entries  쓸 수 있거나 헤더가 남아 있는 엔트리 (로컬 헤더로 찾은 것 + 목차로 찾아 건진 것)
    lost     목차에는 있지만 헤더가 암호화됐고 내용도 건지지 못한 엔트리"""
    judged = result["judged"]
    got = {item["name"]: item for item in result["items"]}
    rows, lost = [], []
    for e in judged["entries"] + judged["headerless"]:
        item = got.get(e["name"]) if e["state"] in USABLE else None
        row = {"name": e["name"], "state": e["state"], "crc_ok": e["crc_ok"],
               "header_offset": e["header_offset"], "compressed_size": e["compressed_size"],
               "original_size": e["original_size"], "safe_length": e["safe_length"],
               "recovered": len(item["payload"]) if item else 0,          # 압축을 풀어 건진 바이트
               "status": item["status"] if item else None,
               "from_directory": bool(e.get("from_directory"))}
        (lost if row["from_directory"] and e["state"] not in USABLE else rows).append(row)
    directory = judged["directory"]
    return rows, lost, {"counts": judged["counts"], "directory_total": directory["total"] if directory else None,
                        "found": len(judged["entries"]), "headerless": len(judged["headerless"])}


def evidence_data(info):
    """판별 근거: identify 가 왜 그 패밀리·모드로 정했는가."""
    if info is None:
        return None
    ranges = info["ranges"]
    return {"confidence": info["confidence"], "mode": info["mode"], "pattern": info["pattern"], "params": info["params"],
            "original_size": info["original_size"], "content_end": info["content_end"], "footer_size": info["footer_size"],
            "full": info["full"], "note": info["note"],
            "ranges_count": len(ranges) if ranges is not None else None,
            "encrypted_bytes": sum(end - start for start, end in ranges) if ranges is not None else None,
            "evidence": info["evidence"], "tied": info.get("tied") or [],
            "candidates": [{"mode": c["mode"], "pattern": c["pattern"], "contradictions": c["contradictions"],
                            "unexplained": c["unexplained"], "same_as": c["same_as"],
                            "picked": c["mode"] in info["mode"].split(" 또는 ")} for c in info["candidates"] or []],
            "marker": info.get("marker"),
            "medusa": ({k: info.get(k) for k in ("interval", "table_interval", "footer_interval", "interval_source")}
                       if info["family"] == "medusa" else None)}


def rule_data(info, simulated_id=None):
    """그 패밀리의 규칙을 적은 패턴 모듈의 출처(SOURCES)와 '확인 못 해 가정한 것'(ASSUMED)."""
    family_id = info["family"] if info else None
    module = None
    if info and info["pattern"]:
        module = patterns.module_of(info["pattern"])
    for candidate in (family_id, simulated_id):
        module = module or next((m for m in patterns.FAMILIES if m.FAMILY == candidate), None)
    if module is None:
        return None
    return {"family": FAMILY_NAMES.get(module.FAMILY, module.FAMILY),
            "from_simulator": family_id != module.FAMILY,          # 판별이 미상이라 시뮬레이터가 쓴 계열의 것을 보여 줌
            "module": f"modules/patterns/{module.FAMILY}.py", "pattern": info["pattern"] if info else None,
            "footer_size": module.FOOTER_SIZE, "pad_to": module.PAD_TO,
            "sources": list(module.SOURCES), "assumed": sorted(module.ASSUMED)}


def recovery_data(result, folder: Path, prefix: str):
    """복구량 요약. 건진 이미지는 folder 에 저장하고 화면에는 번호로 알려 준다."""
    images, paths = [], []
    for item in result["items"]:
        kind = cli.extractor.image_kind(item["payload"])
        if not kind:
            continue
        path = folder / f"{prefix}_image{len(images):03d}.{kind}"
        path.write_bytes(item["payload"])
        paths.append(path)
        images.append({"name": item["name"], "status": item["status"], "kind": kind,
                       "size": len(item["payload"]), "original_size": item["original_size"]})
    text, verified = result["text"], result["verified_text"]
    summary = {"paragraphs": len(text), "text_chars": sum(len(p) for p in text),
               "verified_chars": sum(len(p) for p in verified),      # CRC 로 확인된 온전한 section 에서 나온 글자
               "tail_chars": sum(t["chars"] for t in result["tails"]),   # 잘린 끝 조각 (문장이 중간에서 끊김)
               "tails": result["tails"],
               "preview_chars": len(result["preview"] or ""),
               "items_complete": sum(1 for i in result["items"] if i["status"] == "complete"),
               "items_partial": sum(1 for i in result["items"] if i["status"] == "partial"),
               "images_complete": sum(1 for i in images if i["status"] == "complete"),
               "images_partial": sum(1 for i in images if i["status"] == "partial"),
               "images": images}
    return summary, paths


def document_stem(name: str) -> str:
    """보고서.hwpx / 보고서.hwpx.akira → 보고서 (파일 이름에 못 쓰는 글자는 _ 로)"""
    name = Path(name).name
    cut = name.lower().rfind(".hwpx")
    stem = name[:cut] if cut > 0 else Path(name).stem
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", stem).strip(" .")[:80] or "document"


REBUILD_KINDS = ("strict", "extended", "text", "report")


def rebuild_data(victim: bytes, name: str, folder: Path, prefix: str):
    """복합 복구 + 재조립 (recover_document.recover_file). 실패해도 기본 추출 결과는 남도록 오류는 글로 돌려준다."""
    work = folder / f"{prefix}_rebuild"
    try:
        (work / "in").mkdir(parents=True)
        source = work / "in" / (document_stem(name) + ".hwpx")
        source.write_bytes(victim)
        _result, summary, files = recover_document.recover_file(source, work)
        shutil.rmtree(work / "in", ignore_errors=True)
    except Exception as error:
        shutil.rmtree(work, ignore_errors=True)
        return {"error": f"{type(error).__name__}: {error}"}, {}
    paths = dict(zip(REBUILD_KINDS, files))
    grades = {}
    for entry in summary["entries"]:
        grades[entry["grade"]] = grades.get(entry["grade"], 0) + 1
    modes = {}
    for mode in ("strict", "extended"):
        r = summary["rebuild"][mode]
        modes[mode] = {"file": paths[mode].name, "size": paths[mode].stat().st_size,
                       "body": "피해 문서 본문" if r["body_from_document"] else ("미리보기 글" if r["preview_used"] else "본문 없음"),
                       "images": r["images_included"], "counts": r["counts"],
                       "appendix_resync": r["appendix_resync_elements"], "appendix_fragments": r["appendix_fragments"],
                       "lost_sections": r["lost_sections"], "skipped": r["skipped"], "xml_errors": r["xml_errors"]}
    data = {"error": None, "modes": modes, "grades": grades, "failures": len(summary["failures"]),
            "ranges_source": summary["damage_ranges_source"], "damage_bytes": summary["damage_bytes"],
            "files": {kind: paths[kind].name for kind in REBUILD_KINDS}, "notice": summary["notice"]}
    return data, paths


def recover(src: Path, name: str, number: int, run: str = DEFAULT_RUN):
    uploaded = src.read_bytes()
    head, original, label = [], None, None
    found = already_damaged(uploaded)
    if found is None:                                        # 정상 HWPX → 손상시킨 뒤 복구하고 채점까지
        chosen = RUNS[run]
        original = uploaded
        victim, label, _ = damage(original, chosen, simulator.BASE_SEED + number)
        share = label["encrypted_bytes"] * 100 / max(1, label["original_size"])
        if chosen[1] == "medusa":
            how = f"블록 {label['block_count']}개 중 {len(label['encrypted_blocks'])}개 암호화"
        else:
            how = f"{label['pattern']} 규칙으로 구간 {len(label['encrypted_ranges'])}개 암호화"
        head.append(f"[손상]  시뮬레이터({FAMILY_NAMES.get(chosen[1], chosen[1])}): 원본 {label['original_size']:,} B → "
                    f"피해 문서 {label['victim_size']:,} B, {how} ({share:.1f}%)")
    else:
        victim = uploaded
        head.append("[손상]  이미 암호화된 파일: 손상 단계를 건너뜀 (원본이 없어 채점도 생략)")

    result = cli.extract(victim)
    lines = cli.build_report(Path(Path(name).name), result)
    info = file_info(name, uploaded, victim, result, label, run)
    head = info_lines(info) + [""] + head
    metrics = None
    if original is not None:
        metrics = score(original, victim, result)
        head += [""] + score_lines(metrics)
    lines[1:1] = head + [""]

    judged, prefix = result["judged"], src.stem
    entries, lost, entry_summary = entry_data(result)
    recovery, image_paths = recovery_data(result, src.parent, prefix)
    rebuild, rebuild_paths = rebuild_data(victim, name, src.parent, prefix)
    return {"report": "\n".join(lines),
            "text": "\n".join(result["text"]) or None,
            "preview": result["preview"], "metrics": metrics, "info": info,
            "map": map_data(victim, judged),
            "entries": entries, "lost": lost, "entry_summary": entry_summary,
            "evidence": evidence_data(judged["footer"]),
            "rules": rule_data(judged["footer"], RUNS[run][1] if label else None),
            "recovery": recovery, "rebuild": rebuild,
            "_images": image_paths, "_rebuild": rebuild_paths}     # 밑줄로 시작하는 것은 서버만 쓴다 (파일 위치)


def run_job(job_id: str):
    job = jobs[job_id]
    for number, item in enumerate(job["files"]):
        item["status"] = "running"
        src = JOBS / job_id / item["stored"]
        try:
            item.update(recover(src, item["name"], number, job["run"]))
            item["status"] = "done"
        except Exception as error:
            item["status"] = "failed"
            item["error"] = f"{type(error).__name__}: {error}"
        finally:
            src.unlink(missing_ok=True)
            job["done"] += 1


@app.post("/api/jobs")
async def create_job(files: list[UploadFile], run: str = DEFAULT_RUN):
    pick_run(run)                                            # 원본을 올렸을 때 손상에 쓸 패밀리
    job_id = uuid.uuid4().hex
    folder = JOBS / job_id
    folder.mkdir(parents=True)
    items = []
    for index, upload in enumerate(files):
        if not is_hwpx_name(upload.filename):
            continue
        stored = f"{index:03d}.hwpx"
        (folder / stored).write_bytes(await upload.read())
        items.append({"name": upload.filename, "stored": stored, "status": "queued"})
    if not items:
        raise HTTPException(400, "hwpx 파일이 없습니다")
    jobs[job_id] = {"files": items, "done": 0, "run": run}
    threading.Thread(target=run_job, args=(job_id,), daemon=True).start()
    return {"job_id": job_id, "total": len(items)}


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    job = jobs.get(job_id) or _404()
    return {"done": job["done"], "total": len(job["files"]),
            "files": [{"name": f["name"], "status": f["status"],
                       "family": (f.get("info") or {}).get("family"),
                       "intermittent": (f.get("info") or {}).get("intermittent")} for f in job["files"]]}


@app.get("/api/jobs/{job_id}/files/{index}")
def file_result(job_id: str, index: int):
    job = jobs.get(job_id) or _404()
    if not 0 <= index < len(job["files"]):
        _404()
    f = job["files"][index]
    return {k: f.get(k) for k in ("name", "status", "report", "text", "preview", "metrics", "info", "map", "entries", "lost",
                                     "entry_summary", "evidence", "rules", "recovery", "rebuild", "error")}


IMAGE_TYPES = {"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif", "bmp": "image/bmp"}


@app.get("/api/jobs/{job_id}/files/{index}/images/{number}")
def recovered_image(job_id: str, index: int, number: int):
    """건진 이미지 하나 (썸네일용). 앞부분만 건진 이미지는 브라우저가 그릴 수 있는 데까지만 보인다."""
    job = jobs.get(job_id) or _404()
    if not 0 <= index < len(job["files"]):
        _404()
    paths = job["files"][index].get("_images") or []
    if not 0 <= number < len(paths) or not paths[number].is_file():
        _404()
    return FileResponse(paths[number], media_type=IMAGE_TYPES[paths[number].suffix[1:]],
                        headers={"X-Content-Type-Options": "nosniff"})


@app.get("/api/jobs/{job_id}/files/{index}/rebuild/{kind}")
def rebuilt_file(job_id: str, index: int, kind: str):
    """재조립 결과 내려받기. kind: strict / extended (새 HWPX), text (등급이 붙은 본문), report (보고서 JSON)"""
    job = jobs.get(job_id) or _404()
    if not 0 <= index < len(job["files"]):
        _404()
    path = (job["files"][index].get("_rebuild") or {}).get(kind)
    if path is None or not path.is_file():
        _404()
    return FileResponse(path, media_type="application/octet-stream",
                        headers={"Content-Disposition": content_disposition(path.name)})


def _404():
    raise HTTPException(404, "없는 작업입니다")


# API 뒤에 등록해야 /api 경로를 가리지 않는다
app.mount("/", StaticFiles(directory=ROOT / "docs", html=True))