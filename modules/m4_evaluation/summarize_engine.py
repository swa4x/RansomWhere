"""
summarize_engine.py — evaluate_engine.py 결과를 표로 모은다 (M4). 새로 재는 것은 없다.

출력 (results/evaluation/engine/)
    engine_family.csv         패밀리 x 크기 그룹: 실험군별 복구율, 향상폭(%p, 상대), 이미지·미리보기·재조립 지표
    engine_contribution.csv   기술별 기여도와 Ablation (Final 에서 하나씩 뺐을 때)
    engine_size_groups.csv    1MiB 기준 요약
    engine_rebuild.csv        재조립 평가 (strict / extended)
"""
import csv
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DIR = ROOT / "results" / "evaluation" / "engine"
GROUPS = ("1MiB 미만", "1MiB 이상", "전체")
TEXT = ["B1", "B2", "A", "B", "C", "D", "E", "H", "noCD", "noResync"]


def read(run):
    path = DIR / f"docs_{run}.csv"
    if not path.is_file():
        return []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = [r for r in csv.DictReader(handle) if not r["error"]]
    for row in rows:
        for key, value in row.items():
            if key in ("run", "label", "source", "file", "size_group", "akira_mode", "cause", "error", "ext_false_samples"):
                continue
            try:
                row[key] = float(value) if "." in value else int(value)
            except ValueError:
                row[key] = 0
    return rows


def views():
    """결과 폴더에 있는 docs_<실행>.csv 를 모두 찾는다. Akira(auto)는 2,000,000 B 기준으로 Small / Large 로 나눈다."""
    found = []
    for path in sorted(DIR.glob("docs_*.csv")):
        run = path.stem[5:]
        rows = read(run)
        if not rows:
            continue
        label = rows[0]["label"]
        if any(r["akira_mode"] for r in rows):
            found += [(run, f"{label} [Small]", "small"), (run, f"{label} [Large]", "large")]
        else:
            found.append((run, label, None))
    return found




def write(name, rows):
    with (DIR / name).open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    print(f"→ {DIR / name} ({len(rows)}행)")


def pct(a, b):
    return round(a / b * 100, 2) if b else ""


def main():
    family, contribution, sizes, rebuilt = [], [], [], []
    for run, label, mode in views():
        docs = [r for r in read(run) if mode is None or r["akira_mode"] == mode]
        status = "검증용 피해 파일 실측" if run.endswith("_victims") else "무해 재현 실측"
        for group in GROUPS:
            sub = [r for r in docs if group == "전체" or r["size_group"] == group]
            if not sub:
                continue
            text = [r for r in sub if r["truth_chars"]]
            total = sum(r["truth_chars"] for r in text)
            tot = lambda key, rows=sub: sum(r[key] for r in rows)        # noqa: E731
            mean = lambda key: round(statistics.mean(r[key] / r["truth_chars"] for r in text) * 100, 2) if text else ""  # noqa: E731
            pooled = lambda key: pct(sum(r[key] for r in text), total)   # noqa: E731
            row = {"family": label, "size_group": group, "status": status, "documents": len(sub),
                   "documents_body_damaged": tot("body_damaged")}
            for g in TEXT:
                row[f"{g}_elem_mean"], row[f"{g}_elem_pooled"] = mean(f"{g}_elem"), pooled(f"{g}_elem")
            for g in ("A", "B", "D", "E", "H", "noCD"):
                row[f"{g}_frag_mean"], row[f"{g}_frag_pooled"] = mean(f"{g}_frag"), pooled(f"{g}_frag")
            base, final_e, final_f = row["B2_elem_mean"], row["E_elem_mean"], row["E_frag_mean"]
            if text:
                row.update(gain_elem_pp=round(final_e - base, 2), gain_frag_pp=round(final_f - base, 2),
                           gain_elem_relative_pct=pct(final_e - base, base) if base else "",
                           gain_frag_relative_pct=pct(final_f - base, base) if base else "")
            row.update(
                docs_gain_elem=sum(1 for r in text if r["E_elem"] > r["B2_elem"]),
                docs_gain_frag=sum(1 for r in text if r["E_frag"] > r["B2_elem"]),
                added_elem_chars=sum(r["E_elem"] - r["B2_elem"] for r in text),
                added_frag_chars=sum(r["E_frag"] - r["E_elem"] for r in text),
                elements_not_in_truth_base=tot("not_in_truth_base"), elements_not_in_truth_final=tot("not_in_truth_final"),
                fragment_chars_other_xml=tot("frag_other_xml"), fragment_chars_wrong=tot("frag_wrong"),
                orphan_chars_ok=tot("orphan_chars_ok"), orphan_chars_wrong=tot("orphan_chars_wrong") + tot("orphan_chars_other"),
                cd_documents_with_records=sum(1 for r in sub if r["cd_records"]), cd_eocd_documents=tot("cd_eocd"),
                cd_entries_located=tot("cd_located"), cd_entries_crc_complete=tot("cd_complete"),
                cd_location_candidates=tot("cd_candidates"), cd_sections_located=tot("cd_sections"),
                entries=tot("entries"), entry_complete_rate_base=pct(tot("entries_complete_base"), tot("entries")),
                entry_complete_rate_final=pct(tot("entries_complete_final"), tot("entries")),
                entry_partial_rate_final=pct(tot("entries_partial_final"), tot("entries")),
                images=tot("images"), image_complete_rate_base=pct(tot("images_complete_base"), tot("images")),
                image_complete_rate_final=pct(tot("images_complete_final"), tot("images")),
                image_decodable_rate=pct(tot("images_decodable_final"), tot("images")),
                images_added=tot("images_complete_final") - tot("images_complete_base"),
                images_partial=tot("images_partial"), images_partial_prefix_decodable=tot("images_partial_prefix_decodable"),
                preview_rate_base=pct(tot("preview_base"), len(sub)), preview_rate_final=pct(tot("preview_final"), len(sub)),
                preview_only_documents=tot("preview_only"), preview_new_chars=tot("preview_chars_new"),
                base_ms_mean=round(statistics.mean(r["base_ms"] for r in sub), 1),
                final_ms_mean=round(statistics.mean(r["final_ms"] for r in sub), 1),
                final_ms_median=round(statistics.median(r["final_ms"] for r in sub), 1),
                final_ms_max=round(max(r["final_ms"] for r in sub), 1),
                orphan_ms_mean=round(statistics.mean(r["orphan_ms"] for r in sub), 1),
                orphan_ms_max=round(max(r["orphan_ms"] for r in sub), 1),
                maxrss_mb=max(r["maxrss_mb"] for r in sub))
            family.append(row)
            sizes.append({k: row[k] for k in ("family", "size_group", "status", "documents", "documents_body_damaged",
                                              "B2_elem_mean", "A_frag_mean", "C_elem_mean", "D_elem_mean", "E_elem_mean",
                                              "E_frag_mean", "gain_elem_pp", "gain_frag_pp", "gain_elem_relative_pct",
                                              "gain_frag_relative_pct", "docs_gain_elem", "docs_gain_frag")})
            n = len(sub)
            rebuilt.append({
                "family": label, "size_group": group, "status": status, "documents": n,
                "strict_zip_rate": pct(tot("strict_zip"), n), "strict_xml_rate": pct(tot("strict_xml"), n),
                "strict_reference_ok_rate": pct(tot("strict_refs"), n),
                "strict_body_documents": tot("strict_body"), "strict_body_rate": pct(tot("strict_body"), n),
                "strict_text_mean": round(statistics.mean(r["strict_text"] / r["truth_chars"] for r in text) * 100, 2) if text else "",
                "strict_text_pooled": pct(sum(r["strict_text"] for r in text), total),
                "strict_false_chars": tot("strict_false"), "strict_order_kept_rate": pct(tot("strict_order"), n),
                "strict_image_keep_rate": pct(tot("strict_images"), tot("images")),
                "header_from_document_rate": pct(tot("strict_header_doc"), n),
                "template_entries_mean": round(tot("strict_template") / n, 2),
                "documents_with_dangling_images": sum(1 for r in sub if r["dangling_images"]),
                "style_refs_fixed_documents": sum(1 for r in sub if r["style_refs_fixed"]),
                "extended_zip_rate": pct(tot("ext_zip"), n), "extended_xml_rate": pct(tot("ext_xml"), n),
                "extended_appendix_chars": tot("ext_appendix_chars"), "extended_appendix_chars_ok": tot("ext_text_appendix_ok"),
                "extended_false_chars": tot("ext_false"),
                "preview_only_documents": tot("preview_only"),
                "rebuild_ms_mean": round(statistics.mean(r["rebuild_ms"] for r in sub), 1),
                "hancom_open_checked": "미확인",
            })
            if group == "전체" and text:
                e_frag = sum(r["E_frag"] for r in text)
                e_elem = sum(r["E_elem"] for r in text)
                for name, without_elem, without_frag in (
                        ("목차(CD) 보조 탐색", "noCD_elem", "noCD_frag"),
                        ("DEFLATE 재동기화", "noResync_elem", "noResync_elem"),
                        ("문자 조각 (부분 XML)", "E_elem", "E_elem")):
                    we, wf = sum(r[without_elem] for r in text), sum(r[without_frag] for r in text)
                    contribution.append({
                        "family": label, "status": status, "removed_technique": name,
                        "final_elem_pooled": pct(e_elem, total), "final_frag_pooled": pct(e_frag, total),
                        "without_elem_pooled": pct(we, total), "without_frag_pooled": pct(wf, total),
                        "loss_elem_chars": e_elem - we, "loss_frag_chars": e_frag - wf,
                        "loss_frag_pp": round((e_frag - wf) / total * 100, 2),
                        "documents_affected": sum(1 for r in text if r["E_frag"] != r[without_frag])})
                h_frag = sum(r["H_frag"] for r in text)              # 선택 기능: 켰을 때 더해지는 양
                contribution.append({
                    "family": label, "status": status, "removed_technique": "(선택 기능) 떠돌이 블록 탐색을 켰을 때 추가",
                    "final_elem_pooled": pct(e_elem, total), "final_frag_pooled": pct(h_frag, total),
                    "without_elem_pooled": pct(e_elem, total), "without_frag_pooled": pct(e_frag, total),
                    "loss_elem_chars": 0, "loss_frag_chars": h_frag - e_frag,
                    "loss_frag_pp": round((h_frag - e_frag) / total * 100, 2),
                    "documents_affected": sum(1 for r in text if r["H_frag"] != r["E_frag"])})
    write("engine_family.csv", family)
    write("engine_contribution.csv", contribution)
    write("engine_size_groups.csv", sizes)
    write("engine_rebuild.csv", rebuilt)
    return 0


if __name__ == "__main__":
    sys.exit(main())
