#!/usr/bin/env python3
"""
Loop Guardrail & Self-Evolution Engine for de-aigc-loop Skill.

Subcommands:
1. merge     - Paragraph-by-paragraph anti-regression merger (rolls back any regressed paragraph).
2. evolve    - Extracts verified positive drops & regression lessons into memory/cases.jsonl and memory/evolution_log.md.
3. calibrate - Ingests external CNKI / Zhuque flagged passages, finds local blind spots, and updates memory/blacklist.json.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

SKILL_ROOT = Path(__file__).resolve().parent.parent
MEMORY_DIR = SKILL_ROOT / "memory"


def split_md_blocks(text: str) -> list[str]:
    """Split markdown into blank-line-separated blocks preserving order."""
    return re.split(r"\n\s*\n", text.strip())


def is_prose_block(block: str) -> bool:
    s = block.strip()
    if not s:
        return False
    if (
        s.startswith("#")
        or s.startswith("<!--")
        or s.startswith("```")
        or s.startswith(">")
        or s.startswith("|")
        or re.match(r"^[-*_]{3,}$", s)
        or re.match(r"^\[\^[^\]]+\]:", s)
        or re.match(r"^[-*+]\s+", s)
        or s.startswith("**关键词")
        or s.startswith("**Keywords")
    ):
        return False
    cleaned = re.sub(r"\[\^[^\]]+\]", "", s)
    cleaned = re.sub(r"\*\*([^*]+)\*\*", r"\1", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    zh = len(re.findall(r"[\u4e00-\u9fff]", cleaned))
    en = len(re.findall(r"[A-Za-z]", cleaned))
    return len(cleaned) >= 35 and zh >= 20 and zh >= en


def cmd_merge(args: argparse.Namespace) -> None:
    prev_blocks = split_md_blocks(args.prev_doc.read_text(encoding="utf-8"))
    curr_blocks = split_md_blocks(args.curr_doc.read_text(encoding="utf-8"))
    prev_rep = json.loads(args.prev_report.read_text(encoding="utf-8"))
    curr_rep = json.loads(args.curr_report.read_text(encoding="utf-8"))

    prev_prose_idx = [i for i, b in enumerate(prev_blocks) if is_prose_block(b)]
    curr_prose_idx = [i for i, b in enumerate(curr_blocks) if is_prose_block(b)]

    if len(prev_prose_idx) != len(curr_prose_idx) or len(prev_prose_idx) != len(prev_rep["paragraphs"]):
        print(
            f"[warn] Block alignment mismatch (prev_prose={len(prev_prose_idx)}, curr_prose={len(curr_prose_idx)}, "
            f"prev_rep={len(prev_rep['paragraphs'])}, curr_rep={len(curr_rep['paragraphs'])}). Keeping curr_doc as-is.",
            file=sys.stderr,
        )
        args.out_doc.write_text(args.curr_doc.read_text(encoding="utf-8"), encoding="utf-8")
        summary = {"aligned": False, "kept_new": 0, "rolled_back": 0, "regressions": []}
        if args.out_summary:
            args.out_summary.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        return

    merged_blocks = list(curr_blocks)
    kept_new = 0
    rolled_back = 0
    unchanged = 0
    regressions: list[dict[str, Any]] = []
    improvements: list[dict[str, Any]] = []

    for p_idx, (pb_i, cb_i) in enumerate(zip(prev_prose_idx, curr_prose_idx)):
        p_prev = prev_rep["paragraphs"][p_idx]
        p_curr = curr_rep["paragraphs"][p_idx]

        if prev_blocks[pb_i].strip() == curr_blocks[cb_i].strip():
            unchanged += 1
            continue

        prev_score = float(p_prev["ensemble_score"])
        curr_score = float(p_curr["ensemble_score"])
        delta = round(curr_score - prev_score, 2)

        if curr_score > prev_score + 0.5:
            # Regression detected -> roll back to previous better paragraph!
            merged_blocks[cb_i] = prev_blocks[pb_i]
            rolled_back += 1
            regressions.append(
                {
                    "paragraph": p_idx + 1,
                    "section": p_curr["section"],
                    "prev_score": prev_score,
                    "curr_score": curr_score,
                    "delta": delta,
                    "prev_text": p_prev["text"],
                    "regressed_text": p_curr["text"],
                }
            )
        else:
            kept_new += 1
            if delta <= -10.0:
                improvements.append(
                    {
                        "paragraph": p_idx + 1,
                        "section": p_curr["section"],
                        "prev_score": prev_score,
                        "curr_score": curr_score,
                        "delta": delta,
                        "before": p_prev["text"],
                        "after": p_curr["text"],
                    }
                )

    args.out_doc.parent.mkdir(parents=True, exist_ok=True)
    args.out_doc.write_text("\n\n".join(merged_blocks) + "\n", encoding="utf-8")

    summary = {
        "aligned": True,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "unchanged": unchanged,
        "kept_new": kept_new,
        "rolled_back": rolled_back,
        "regressions": regressions,
        "improvements": improvements,
    }
    if args.out_summary:
        args.out_summary.parent.mkdir(parents=True, exist_ok=True)
        args.out_summary.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        f"[MERGE] unchanged={unchanged} | kept_improved={kept_new} | rolled_back_regressions={rolled_back} -> {args.out_doc.name}"
    )


def cmd_evolve(args: argparse.Namespace) -> None:
    before = json.loads(args.before_report.read_text(encoding="utf-8"))
    after = json.loads(args.after_report.read_text(encoding="utf-8"))

    cases_path = MEMORY_DIR / "cases.jsonl"
    log_path = MEMORY_DIR / "evolution_log.md"

    existing_ids: set[str] = set()
    if cases_path.exists():
        for line in cases_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    existing_ids.add(json.loads(line).get("id", ""))
                except json.JSONDecodeError:
                    pass

    new_positives: list[dict[str, Any]] = []
    new_regressions: list[dict[str, Any]] = []
    ts_tag = time.strftime("%Y%m%d_%H%M%S")

    # 1. Extract top drops from before -> after (when paragraph count aligns)
    if len(before["paragraphs"]) == len(after["paragraphs"]):
        for pb, pa in zip(before["paragraphs"], after["paragraphs"]):
            delta = round(pa["ensemble_score"] - pb["ensemble_score"], 2)
            if delta <= -30.0 and pa["ensemble_score"] < 35.0:
                cid = f"pos_{ts_tag}_p{pa['index']}"
                new_positives.append(
                    {
                        "id": cid,
                        "type": "positive",
                        "domain": args.task_label,
                        "section": pa["section"],
                        "before_score": pb["ensemble_score"],
                        "after_score": pa["ensemble_score"],
                        "delta": delta,
                        "key_lesson": f"自动进化正例：综合分 {pb['ensemble_score']:.1f}% -> {pa['ensemble_score']:.1f}% (降幅 {abs(delta):.1f}%)。",
                        "before": pb["text"][:450],
                        "after": pa["text"][:450],
                    }
                )

    # Keep top 3 strongest drops per run to avoid bloating memory
    new_positives.sort(key=lambda x: x["delta"])
    new_positives = new_positives[:3]

    # 2. Extract any rolled-back regressions from merge logs
    for mpath in args.merge_logs or []:
        if not mpath.exists():
            continue
        mdata = json.loads(mpath.read_text(encoding="utf-8"))
        for reg in mdata.get("regressions", []):
            if reg["delta"] >= 10.0:
                cid = f"reg_{ts_tag}_p{reg['paragraph']}"
                new_regressions.append(
                    {
                        "id": cid,
                        "type": "regression",
                        "domain": args.task_label,
                        "section": reg["section"],
                        "before_score": reg["prev_score"],
                        "after_score": reg["curr_score"],
                        "delta": reg["delta"],
                        "key_lesson": f"防反弹自动拦截：改写导致分数上升 +{reg['delta']:.1f}%，已自动回滚。",
                        "before": reg["prev_text"][:450],
                        "after": reg["regressed_text"][:450],
                    }
                )

    new_regressions = new_regressions[:2]

    added = new_positives + new_regressions
    if added:
        with cases_path.open("a", encoding="utf-8") as f:
            for item in added:
                if item["id"] not in existing_ids:
                    f.write(json.dumps(item, ensure_ascii=False) + "\n")

    sb, sa = before["summary"], after["summary"]
    entry_lines = [
        "",
        f"## 自动进化记录（{time.strftime('%Y-%m-%d %H:%M')} · {args.task_label}）",
        f"- **检测指标演进**：模拟知网 AI 率 `{sb['cnki_est_aigc_rate']:.2f}% → {sa['cnki_est_aigc_rate']:.2f}%`，"
        f"综合风险分 `{sb['ensemble_weighted_avg']:.2f}% → {sa['ensemble_weighted_avg']:.2f}%`，"
        f"红/黄/绿 `{sb['high_risk_paragraphs']}/{sb['medium_risk_paragraphs']}/{sb['low_risk_paragraphs']} → "
        f"{sa['high_risk_paragraphs']}/{sa['medium_risk_paragraphs']}/{sa['low_risk_paragraphs']}`。",
        f"- **新增记忆样本**：优质正例 `{len(new_positives)}` 条，防反弹负例 `{len(new_regressions)}` 条（已写入 `memory/cases.jsonl`）。",
    ]
    with log_path.open("a", encoding="utf-8") as f:
        f.write("\n".join(entry_lines) + "\n")

    print(
        f"[EVOLVE] Added {len(new_positives)} positive + {len(new_regressions)} regression cases to memory/cases.jsonl and logged to evolution_log.md"
    )


def cmd_calibrate(args: argparse.Namespace) -> None:
    """Ingest external CNKI/Zhuque flagged paragraphs to detect blind spots and enrich blacklist."""
    raw = args.flagged_file.read_text(encoding="utf-8").strip()
    passages = [p.strip() for p in re.split(r"\n\s*\n", raw) if len(p.strip()) >= 20]
    if not passages:
        print("[CALIBRATE] No valid passages found in flagged file.", file=sys.stderr)
        return

    # Extract frequent 4-gram Chinese phrases across external flagged passages
    ngram_counter: Counter[str] = Counter()
    for p in passages:
        for seg in re.findall(r"[\u4e00-\u9fff]{4,}", p):
            for i in range(len(seg) - 3):
                ngram_counter[seg[i : i + 4]] += 1

    # Also check known high-risk cues
    top_ngrams = [ng for ng, cnt in ngram_counter.most_common(12) if cnt >= 2]

    bl_path = MEMORY_DIR / "blacklist.json"
    bl_data = json.loads(bl_path.read_text(encoding="utf-8"))
    existing_regexes = {item["regex"] for item in bl_data.get("patterns", [])}

    added_terms: list[str] = []
    if args.add_terms:
        for term in args.add_terms:
            esc = re.escape(term)
            if esc not in existing_regexes:
                bl_data["patterns"].append(
                    {
                        "regex": esc,
                        "label": f"外部{args.source.upper()}标红校准词「{term}」",
                        "weight": 9.5 if args.source == "cnki" else 8.0,
                        "source": f"external_{args.source}",
                        "hits": 1,
                    }
                )
                existing_regexes.add(esc)
                added_terms.append(term)

    if added_terms:
        bl_data["updated_at"] = time.strftime("%Y-%m-%d")
        bl_path.write_text(json.dumps(bl_data, ensure_ascii=False, indent=2), encoding="utf-8")

    log_path = MEMORY_DIR / "evolution_log.md"
    with log_path.open("a", encoding="utf-8") as f:
        f.write(
            f"\n## 外部校准记录（{time.strftime('%Y-%m-%d %H:%M')} · 来源：{args.source.upper()}）\n"
            f"- **导入标红段落数**：{len(passages)} 段\n"
            f"- **高频共现片段**：{', '.join(top_ngrams) if top_ngrams else '无跨段重复4-gram'}\n"
            f"- **新增黑名单词条**：{', '.join(added_terms) if added_terms else '待人工复核后补充'}\n"
        )

    print(
        f"[CALIBRATE] source={args.source} | passages={len(passages)} | recurring_4grams={top_ngrams} | added_blacklist={added_terms}"
    )


def cmd_select(args: argparse.Namespace) -> None:
    """Score multiple candidate rewrites per paragraph on the dual offline detector and pick lowest-risk winners."""
    sys.path.insert(0, str(SKILL_ROOT / "scripts"))
    import detect

    cands_map: dict[str, list[str]] = json.loads(args.candidates.read_text(encoding="utf-8"))
    device = detect.pick_device(force_cpu=args.cpu)
    dets = {k: detect.NeuralDetector(k, detect.MODEL_SPECS[k], device=device, offline=True) for k in ["anx2026", "zhv3"]}
    patterns = detect.load_blacklist_patterns(MEMORY_DIR / "blacklist.json")

    winners: dict[str, dict[str, Any]] = {}
    for pid, options in cands_map.items():
        best: dict[str, Any] | None = None
        for idx, txt in enumerate(options, start=1):
            a = dets["anx2026"].score_chunks([txt])[0]
            z = dets["zhv3"].score_chunks([txt])[0]
            base = 0.55 * a + 0.45 * z
            nf = round(0.65 * base + 0.35 * max(a, z), 2) if abs(a - z) >= 45.0 else round(base, 2)
            sr = detect.analyze_cnki_style(txt, patterns)[0]
            ens = round(0.78 * nf + 0.22 * sr, 2)
            rec = {"candidate": idx, "ensemble_score": ens, "anx2026": a, "zhv3": z, "style_risk": sr, "text": txt}
            if best is None or ens < best["ensemble_score"]:
                best = rec
        if best:
            winners[pid] = best
            print(
                f"[SELECT] {pid} -> C{best['candidate']} | ens={best['ensemble_score']:.1f}% "
                f"(anx2026={best['anx2026']:.1f}%, zhv3={best['zhv3']:.1f}%, style={best['style_risk']:.1f}%)"
            )

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(winners, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="de-aigc-loop guardrail & evolution CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_merge = sub.add_parser("merge")
    p_merge.add_argument("--prev-doc", type=Path, required=True)
    p_merge.add_argument("--prev-report", type=Path, required=True)
    p_merge.add_argument("--curr-doc", type=Path, required=True)
    p_merge.add_argument("--curr-report", type=Path, required=True)
    p_merge.add_argument("--out-doc", type=Path, required=True)
    p_merge.add_argument("--out-summary", type=Path, default=None)
    p_merge.set_defaults(func=cmd_merge)

    p_sel = sub.add_parser("select")
    p_sel.add_argument("--candidates", type=Path, required=True, help="JSON mapping paragraph id -> list of candidate texts")
    p_sel.add_argument("--out", type=Path, default=None, help="Output JSON of winning candidates")
    p_sel.add_argument("--cpu", action="store_true")
    p_sel.set_defaults(func=cmd_select)

    p_ev = sub.add_parser("evolve")
    p_ev.add_argument("--before-report", type=Path, required=True)
    p_ev.add_argument("--after-report", type=Path, required=True)
    p_ev.add_argument("--merge-logs", nargs="*", type=Path, default=[])
    p_ev.add_argument("--task-label", type=str, default="通用学术论文")
    p_ev.set_defaults(func=cmd_evolve)

    p_cal = sub.add_parser("calibrate")
    p_cal.add_argument("--source", choices=["cnki", "zhuque", "other"], default="cnki")
    p_cal.add_argument("--flagged-file", type=Path, required=True)
    p_cal.add_argument("--add-terms", nargs="*", default=[])
    p_cal.set_defaults(func=cmd_calibrate)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
