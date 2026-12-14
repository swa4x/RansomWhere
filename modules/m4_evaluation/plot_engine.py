"""
plot_engine.py — 복합 복구 엔진 결과 그래프 (발표용). summarize_engine.py 의 CSV 만 읽는다.

출력: results/evaluation/engine/charts/engine_{recovery,contribution,rebuild}.png
"""
import csv
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
DIR = ROOT / "results" / "evaluation" / "engine"
BLUE, ORANGE, GREEN, INK, GRID = "#257de0", "#f47230", "#00b894", "#1f2933", "#d9dee4"
for name in ("Noto Sans CJK KR", "NanumGothic", "Malgun Gothic"):
    if any(f.name == name for f in font_manager.fontManager.ttflist):
        plt.rcParams["font.family"] = name
        break
plt.rcParams["axes.unicode_minus"] = False


def read(name):
    with (DIR / name).open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def style(ax):
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID)
    ax.tick_params(colors=INK, length=0)
    ax.set_axisbelow(True)


def main():
    out = DIR / "charts"
    out.mkdir(parents=True, exist_ok=True)
    rows = [r for r in read("engine_family.csv") if r["size_group"] == "전체"]
    short = lambda name: name.split(" · ")[-1].replace(" [", "\n[").replace("_victims", "\n(피해 파일)")   # noqa: E731
    labels = [short(r["family"]).replace("play_", "play_\n").replace("agenda_", "agenda_\n") for r in rows]
    fig, ax = plt.subplots(figsize=(13, 6.2), dpi=160)
    series = (("B2_elem_pooled", "기존 방식 (완성된 글자 요소)", BLUE), ("D_elem_pooled", "목차 + DEFLATE (완성된 글자 요소)", ORANGE),
              ("E_frag_pooled", "최종 엔진 (문자 조각 포함, 별도 지표)", GREEN))
    series = (series[0], series[2])            # 요소 기준 증가가 없으면 두 막대로 충분하다
    width = 0.36
    for i, (key, name, color) in enumerate(series):
        xs = [x + (i - 0.5) * (width + 0.02) for x in range(len(rows))]
        ax.bar(xs, [float(r[key]) for r in rows], width, color=color, label=name)
    for x, r in enumerate(rows):
        gain = float(r["E_frag_pooled"]) - float(r["B2_elem_pooled"])
        if gain >= 0.05:
            ax.text(x + width / 2, float(r["E_frag_pooled"]) + 1.5, f"+{gain:.2f}%p", ha="center", fontsize=9, color=INK)
    ax.set_xticks(range(len(rows)))
    ax.set_xticklabels(labels, fontsize=9.5)
    ax.set_ylim(0, 108)
    ax.set_ylabel("본문 글자 복구율 (전체 글자 합산, %)", color=INK)
    ax.yaxis.grid(True, color=GRID, linewidth=0.8)
    style(ax)
    ax.legend(frameon=False, loc="upper center", ncol=2, bbox_to_anchor=(0.5, 1.1))
    ax.set_title("설정별 본문 복구율: 기존 main 과 복합 복구 엔진 (원본 100개, 무해 재현, 글자 합산)",
                 color=INK, fontsize=12, pad=34)
    fig.tight_layout()
    fig.savefig(out / "engine_recovery.png")
    plt.close(fig)

    contrib = [r for r in read("engine_contribution.csv")]
    families = [f for f in dict.fromkeys(r["family"] for r in contrib)
                if any(float(r["loss_frag_pp"]) > 0 for r in contrib if r["family"] == f and "선택 기능" not in r["removed_technique"])]
    techniques = (("목차(CD) 보조 탐색", BLUE), ("DEFLATE 재동기화", ORANGE))
    fig, ax = plt.subplots(figsize=(11, 5.6), dpi=160)
    height = 0.25
    for i, (tech, color) in enumerate(techniques):
        values = [next(float(r["loss_frag_pp"]) for r in contrib if r["family"] == f and r["removed_technique"] == tech)
                  for f in families]
        ys = [y + (i - 0.5) * (height + 0.02) for y in range(len(families))]
        ax.barh(ys, values, height, color=color, label=tech)
        for y, v in zip(ys, values):
            if v > 0:
                ax.text(v + 0.05, y, f"{v:.2f}", va="center", fontsize=8.5, color=INK)
    ax.set_yticks(range(len(families)))
    ax.set_yticklabels([f.split(" · ")[-1] for f in families])
    ax.invert_yaxis()
    ax.set_xlabel("그 기술을 뺐을 때 줄어드는 복구율 (%p, 문자 조각 포함 지표)", color=INK)
    ax.xaxis.grid(True, color=GRID, linewidth=0.8)
    style(ax)
    ax.legend(frameon=False, loc="lower right")
    ax.set_title("기술을 하나씩 뺐을 때 (Ablation): 어느 기술이 실제로 일했나", color=INK, fontsize=12)
    fig.tight_layout()
    fig.savefig(out / "engine_contribution.png")
    plt.close(fig)

    rebuilt = [r for r in read("engine_rebuild.csv") if r["size_group"] == "전체"]
    fig, ax = plt.subplots(figsize=(11, 5.6), dpi=160)
    names = [r["family"].split(" · ")[-1] for r in rebuilt]
    body = [float(r["strict_body_rate"]) for r in rebuilt]
    preview = [float(r["preview_only_documents"]) / float(r["documents"]) * 100 for r in rebuilt]
    ax.barh(range(len(names)), body, 0.6, color=BLUE, label="피해 문서의 본문으로 재조립")
    ax.barh(range(len(names)), preview, 0.6, left=[b + 0.4 for b in body], color=ORANGE, label="본문 없이 미리보기 글만 실음")
    for y, (b, p) in enumerate(zip(body, preview)):
        ax.text(b + p + 1.5, y, f"{b:.0f}%" + (f" + {p:.0f}%" if p else ""), va="center", fontsize=9, color=INK)
    ax.set_yticks(range(len(names)))
    ax.set_yticklabels(names)
    ax.invert_yaxis()
    ax.set_xlim(0, 112)
    ax.set_xlabel("문서 비율 (%)   ※ 자동 구조 검사 기준. 한글 열람은 재조립본 3개만 직접 확인", color=INK)
    ax.xaxis.grid(True, color=GRID, linewidth=0.8)
    style(ax)
    ax.legend(frameon=False, loc="lower right")
    ax.set_title("재조립한 문서에 무엇이 실렸나 (Strict 방식)", color=INK, fontsize=12)
    fig.tight_layout()
    fig.savefig(out / "engine_rebuild.png")
    plt.close(fig)
    print("→", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
