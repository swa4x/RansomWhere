"""
no_text.py — 본문을 얻지 못한 문서의 원인 확인 (M4)

피해 문서에서 본문 글자가 0 자인 문서를 찾아, 문서마다 이유를 보여 준다.
    section 못 찾음        section 의 로컬 헤더가 암호화됨 (식별불가)
    section 암호화         헤더는 찾았지만 데이터 첫 바이트부터 암호화
    앞부분에 글자 없음     부분손상 section 을 안전 길이까지 풀었지만 그 안에 닫힌 <hp:t> 가 없음

실행:  python modules/m4_evaluation/no_text.py
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for folder in ("common", "m2_detector", "m3_recovery"):
    sys.path.insert(0, str(ROOT / "modules" / folder))
from extractor import extract, SECTION        # noqa: E402

VICTIMS = ROOT / "dataset" / "sim_medusa_v4"


def main():
    files = sorted(VICTIMS.glob("*.hwpx"))
    reasons = {}
    for path in files:
        result = extract(path.read_bytes())
        if result["text"]:
            continue
        found = [e for e in result["judged"]["entries"] if SECTION.match(e["name"])]
        payloads = {i["name"]: i["payload"] for i in result["items"]}
        if not found:
            reason, detail = "section 못 찾음", ""
        elif not any(e["name"] in payloads for e in found):
            reason, detail = "section 암호화", ", ".join(f"{e['name']} [{e['state']}]" for e in found)
        else:
            reason = "앞부분에 글자 없음"
            parts = []
            for e in found:
                payload = payloads.get(e["name"], b"")
                parts.append(f"{e['name']} [{e['state']}] 안전 길이 {e['safe_length']:,} B → 풀린 XML {len(payload):,} B, "
                             f"<hp:p {len(re.findall(rb'<hp:p[ >]', payload))}개, <hp:t {len(re.findall(rb'<hp:t[ >/]', payload))}개, "
                             f"</hp:t> {payload.count(b'</hp:t>')}개")
            detail = "; ".join(parts)
        preview = f"미리보기 {len(result['preview']):,}자" if result["preview"] else "미리보기 없음"
        reasons.setdefault(reason, []).append(f"{path.name[:50]} ({preview}) {detail}")

    total = sum(len(v) for v in reasons.values())
    print(f"피해 문서 {len(files)}개 중 본문 0자: {total}개")
    for reason, items in reasons.items():
        print(f"\n[{reason}] {len(items)}개")
        for line in items:
            print("  -", line)
    return 0


if __name__ == "__main__":
    sys.exit(main())