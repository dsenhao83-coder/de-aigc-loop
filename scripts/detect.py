#!/usr/bin/env python3
"""
de-aigc-loop Lightweight Offline Chinese AIGC Detector (2025-2026 Dual Classifier).

Engines:
1. AnxForever/chinese-ai-detector-bert (2026, DeepSeek/Gemini/GPT/Claude + mixed boundary)
2. yuchuantian/AIGC_detector_zhv3 (2025.06, ICLR MPU, DeepSeek-V3/Qwen2.5/GPT-4-Turbo)
3. Dynamic CNKI stylometric diagnostics loaded live from memory/blacklist.json
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import statistics
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

SKILL_ROOT = Path(__file__).resolve().parent.parent
_LOCAL_CACHE = SKILL_ROOT / ".hf_cache"
_WORKSPACE_CACHE = SKILL_ROOT.parent.parent.parent / "aigc_loop" / ".hf_cache"
_DEFAULT_CACHE = _LOCAL_CACHE if _LOCAL_CACHE.exists() or not _WORKSPACE_CACHE.exists() else _WORKSPACE_CACHE
os.environ.setdefault("HF_HOME", str(_DEFAULT_CACHE))
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

import torch
from transformers import AutoModelForSequenceClassification, AutoTokenizer

MODEL_SPECS = {
    "anx2026": "AnxForever/chinese-ai-detector-bert",
    "zhv3": "yuchuantian/AIGC_detector_zhv3",
}


@dataclass
class ParagraphResult:
    index: int
    section: str
    line_no: int
    char_count: int
    preview: str
    text: str
    anx2026_score: float
    zhv3_score: float
    neural_fused: float
    style_risk: float
    ensemble_score: float
    max_chunk_score: float
    risk_tier: str  # HIGH, MEDIUM, LOW
    conflict_flag: bool
    sentence_count: int
    mean_sent_len: float
    sent_len_cv: float
    style_flags: list[str] = field(default_factory=list)


def load_blacklist_patterns(blacklist_path: Path) -> list[tuple[str, str, float]]:
    if not blacklist_path.exists():
        return []
    data = json.loads(blacklist_path.read_text(encoding="utf-8"))
    out: list[tuple[str, str, float]] = []
    for item in data.get("patterns", []):
        out.append((item["regex"], item["label"], float(item.get("weight", 7.0))))
    return out


def is_mostly_chinese(text: str) -> bool:
    zh_chars = len(re.findall(r"[\u4e00-\u9fff]", text))
    alpha_chars = len(re.findall(r"[A-Za-z]", text))
    if zh_chars < 20:
        return False
    return zh_chars >= alpha_chars


def clean_markdown_inline(text: str) -> str:
    text = re.sub(r"\[\^[^\]]+\]", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"\*([^*]+)\*", r"\1", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def extract_paragraphs_from_markdown(path: Path, zh_only: bool = True) -> list[dict[str, Any]]:
    raw = path.read_text(encoding="utf-8")

    def _blank_lines(match: re.Match[str]) -> str:
        return "\n" * match.group(0).count("\n")

    raw = re.sub(r"<!--.*?-->", _blank_lines, raw, flags=re.DOTALL)
    lines = raw.splitlines()

    paragraphs: list[dict[str, Any]] = []
    current_section = "正文"
    in_code_block = False
    buf_lines: list[str] = []
    buf_start_line = 1

    def flush_buf() -> None:
        nonlocal buf_lines
        if not buf_lines:
            return
        raw_block = "\n".join(buf_lines)
        joined = " ".join(l.strip() for l in buf_lines).strip()
        buf_lines = []
        cleaned = clean_markdown_inline(joined)
        if len(cleaned) < 35:
            return
        if zh_only and not is_mostly_chinese(cleaned):
            return
        paragraphs.append(
            {
                "section": current_section,
                "line_no": buf_start_line,
                "raw_block": raw_block,
                "text": cleaned,
            }
        )

    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        if stripped.startswith("```"):
            flush_buf()
            in_code_block = not in_code_block
            continue
        if in_code_block:
            continue

        m_head = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if m_head:
            flush_buf()
            current_section = clean_markdown_inline(m_head.group(2))
            continue

        if (
            not stripped
            or re.match(r"^[-*_]{3,}$", stripped)
            or re.match(r"^\[\^[^\]]+\]:", stripped)
            or stripped.startswith(">")
            or stripped.startswith("|")
            or re.match(r"^[-*+]\s+", stripped)
            or stripped.startswith("**关键词")
            or stripped.startswith("**Keywords")
        ):
            flush_buf()
            continue

        if not buf_lines:
            buf_start_line = idx
        buf_lines.append(stripped)

    flush_buf()
    return paragraphs


def extract_paragraphs_from_docx(path: Path, zh_only: bool = True) -> list[dict[str, Any]]:
    from docx import Document

    doc = Document(str(path))
    paragraphs: list[dict[str, Any]] = []
    current_section = "正文"
    for idx, p in enumerate(doc.paragraphs, start=1):
        text = p.text.strip()
        if not text:
            continue
        style_name = (p.style.name or "").lower() if p.style else ""
        if "heading" in style_name or "标题" in style_name:
            current_section = text
            continue
        if len(text) < 35:
            continue
        if zh_only and not is_mostly_chinese(text):
            continue
        paragraphs.append(
            {
                "section": current_section,
                "line_no": idx,
                "raw_block": text,
                "text": text,
            }
        )
    return paragraphs


def load_paragraphs(path: Path, zh_only: bool = True) -> list[dict[str, Any]]:
    if path.suffix.lower() == ".docx":
        return extract_paragraphs_from_docx(path, zh_only=zh_only)
    return extract_paragraphs_from_markdown(path, zh_only=zh_only)


def chunk_text(text: str, max_chars: int = 400, overlap: int = 60) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    chunks: list[str] = []
    start = 0
    n = len(text)
    while start < n:
        end = min(start + max_chars, n)
        if end < n:
            boundary = max(
                text.rfind("。", start + max_chars // 2, end),
                text.rfind("；", start + max_chars // 2, end),
            )
            if boundary != -1:
                end = boundary + 1
        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= n:
            break
        start = max(end - overlap, start + 1)
    return chunks


def analyze_cnki_style(
    text: str, patterns: list[tuple[str, str, float]]
) -> tuple[float, int, float, float, list[str]]:
    flags: list[str] = []
    score = 0.0

    for pattern, desc, weight in patterns:
        matches = re.findall(pattern, text)
        if matches:
            count = len(matches)
            score += weight * (1.0 + 0.5 * (count - 1))
            sample = matches[0] if isinstance(matches[0], str) else str(matches[0])
            flags.append(f"{desc} x{count} (如「{sample[:24]}」)")

    sentences = [s.strip() for s in re.split(r"[。！？!?]+", text) if len(s.strip()) >= 4]
    sent_count = len(sentences)
    if sent_count > 0:
        lengths = [len(s) for s in sentences]
        mean_len = statistics.mean(lengths)
        cv = (statistics.stdev(lengths) / mean_len) if (sent_count >= 3 and mean_len > 0) else 0.0
    else:
        mean_len = float(len(text))
        cv = 0.0

    if sent_count >= 3 and cv < 0.25:
        score += 18.0
        flags.append(f"句长高度均匀/低突发度 (CV={cv:.2f}, 均长={mean_len:.0f}字)")
    elif sent_count >= 3 and cv < 0.35:
        score += 10.0
        flags.append(f"句长偏均匀 (CV={cv:.2f}, 均长={mean_len:.0f}字)")

    if mean_len >= 65:
        score += 14.0
        flags.append(f"平均句长过长 ({mean_len:.0f}字/句)")
    elif mean_len >= 50:
        score += 7.0
        flags.append(f"平均句长偏长 ({mean_len:.0f}字/句)")

    semicolon_clauses = [c.strip() for c in text.split("；") if len(c.strip()) >= 8]
    if len(semicolon_clauses) >= 3:
        prefixes = [c[:2] for c in semicolon_clauses]
        top_p = max(set(prefixes), key=prefixes.count)
        if prefixes.count(top_p) >= 2:
            score += 15.0
            flags.append(f"工整排比分号句 ({len(semicolon_clauses)}段，重复「{top_p}」)")
        else:
            score += 8.0
            flags.append(f"多段分号并列 ({len(semicolon_clauses)}段)")

    enum_lists = re.findall(r"[\u4e00-\u9fff]{2,8}、[\u4e00-\u9fff]{2,8}(?:与|和|及)[\u4e00-\u9fff]{2,8}", text)
    if len(enum_lists) >= 3:
        score += 12.0
        flags.append(f"高频三元并列词组 x{len(enum_lists)} (如「{enum_lists[0]}」)")
    elif len(enum_lists) == 2:
        score += 6.0
        flags.append("三元并列词组 x2")

    normalized = 100.0 * (1.0 - math.exp(-score / 55.0))
    return round(normalized, 2), sent_count, round(mean_len, 1), round(cv, 3), flags


class NeuralDetector:
    def __init__(self, key: str, model_id: str, device: torch.device, offline: bool = False):
        self.key = key
        self.model_id = model_id
        self.device = device
        t0 = time.time()
        print(f"[load] {key}: {model_id} (device={device}, offline={offline})...", file=sys.stderr)
        self.tokenizer = AutoTokenizer.from_pretrained(model_id, local_files_only=offline)
        self.model = AutoModelForSequenceClassification.from_pretrained(model_id, local_files_only=offline)
        self.model.to(device)
        self.model.eval()
        self.num_labels = getattr(self.model.config, "num_labels", 2)
        self.ai_label_idx = self._resolve_ai_label_index()
        print(
            f"[ready] {key} in {time.time() - t0:.1f}s | num_labels={self.num_labels} "
            f"| id2label={self.model.config.id2label} -> ai_idx={self.ai_label_idx}",
            file=sys.stderr,
        )

    def _resolve_ai_label_index(self) -> int:
        if self.num_labels == 1:
            return 0
        id2label = getattr(self.model.config, "id2label", {}) or {}
        for idx, label in id2label.items():
            low = str(label).lower()
            if any(tok in low for tok in ("ai", "gpt", "machine", "generated", "fake", "bot")):
                return int(idx)
        for idx, label in id2label.items():
            low = str(label).lower()
            if any(tok in low for tok in ("human", "real")):
                return 1 - int(idx)
        return 1

    @torch.no_grad()
    def score_chunks(self, chunks: list[str], batch_size: int = 8) -> list[float]:
        probs: list[float] = []
        for i in range(0, len(chunks), batch_size):
            batch = chunks[i : i + batch_size]
            enc = self.tokenizer(
                batch,
                padding=True,
                truncation=True,
                max_length=512,
                return_tensors="pt",
            )
            enc = {k: v.to(self.device) for k, v in enc.items()}
            logits = self.model(**enc).logits
            if self.num_labels == 1:
                ai_probs = torch.sigmoid(logits.squeeze(-1)).detach().cpu().tolist()
                if isinstance(ai_probs, float):
                    ai_probs = [ai_probs]
            else:
                ai_probs = torch.softmax(logits, dim=-1)[:, self.ai_label_idx].detach().cpu().tolist()
            probs.extend(round(p * 100.0, 2) for p in ai_probs)
        return probs


def pick_device(force_cpu: bool = False) -> torch.device:
    if not force_cpu:
        if torch.backends.mps.is_available():
            return torch.device("mps")
        if torch.cuda.is_available():
            return torch.device("cuda")
    return torch.device("cpu")


def evaluate_document(
    input_path: Path,
    detectors: dict[str, NeuralDetector],
    blacklist_path: Path,
    zh_only: bool = True,
) -> dict[str, Any]:
    raw_paras = load_paragraphs(input_path, zh_only=zh_only)
    if not raw_paras:
        raise ValueError(f"No valid Chinese paragraphs extracted from {input_path}")

    patterns = load_blacklist_patterns(blacklist_path)

    all_chunks: list[str] = []
    para_chunk_slices: list[tuple[int, int]] = []
    for p in raw_paras:
        chunks = chunk_text(p["text"])
        start = len(all_chunks)
        all_chunks.extend(chunks)
        para_chunk_slices.append((start, len(all_chunks)))

    chunk_scores_by_model = {k: det.score_chunks(all_chunks) for k, det in detectors.items()}

    results: list[ParagraphResult] = []
    for i, p in enumerate(raw_paras):
        s_idx, e_idx = para_chunk_slices[i]
        p_chunks = all_chunks[s_idx:e_idx]
        weights = [len(c) for c in p_chunks]
        w_sum = sum(weights) or 1

        def weighted_score(key: str) -> tuple[float, float]:
            vals = chunk_scores_by_model[key][s_idx:e_idx]
            w_avg = sum(v * w for v, w in zip(vals, weights)) / w_sum
            return round(w_avg, 2), round(max(vals), 2)

        has_anx = "anx2026" in detectors
        has_zhv3 = "zhv3" in detectors

        anx_s, anx_max = weighted_score("anx2026") if has_anx else (0.0, 0.0)
        zhv3_s, zhv3_max = weighted_score("zhv3") if has_zhv3 else (0.0, 0.0)

        conflict = False
        if has_anx and has_zhv3:
            # Conflict-aware fusion: prioritize 2026 AnxForever (55%) + 2025 zhv3 (45%);
            # if models strongly disagree (|diff| >= 45), lift floor conservatively so blind spots aren't masked.
            base_avg = 0.55 * anx_s + 0.45 * zhv3_s
            hi = max(anx_s, zhv3_s)
            if abs(anx_s - zhv3_s) >= 45.0:
                conflict = True
                neural_fused = round(0.65 * base_avg + 0.35 * hi, 2)
            else:
                neural_fused = round(base_avg, 2)
            max_chunk = round(max(anx_max, zhv3_max), 2)
        elif has_anx:
            neural_fused = anx_s
            max_chunk = anx_max
        else:
            neural_fused = zhv3_s
            max_chunk = zhv3_max

        style_risk, sent_cnt, mean_len, cv, flags = analyze_cnki_style(p["text"], patterns)
        ensemble = round(0.78 * neural_fused + 0.22 * style_risk, 2)

        if ensemble >= 65.0 or neural_fused >= 75.0:
            tier = "HIGH"
        elif ensemble >= 35.0 or neural_fused >= 40.0:
            tier = "MEDIUM"
        else:
            tier = "LOW"

        preview = p["text"][:42] + ("…" if len(p["text"]) > 42 else "")
        results.append(
            ParagraphResult(
                index=i + 1,
                section=p["section"],
                line_no=p["line_no"],
                char_count=len(p["text"]),
                preview=preview,
                text=p["text"],
                anx2026_score=anx_s,
                zhv3_score=zhv3_s,
                neural_fused=neural_fused,
                style_risk=style_risk,
                ensemble_score=ensemble,
                max_chunk_score=max_chunk,
                risk_tier=tier,
                conflict_flag=conflict,
                sentence_count=sent_cnt,
                mean_sent_len=mean_len,
                sent_len_cv=cv,
                style_flags=flags,
            )
        )

    total_chars = sum(r.char_count for r in results)
    w_anx = round(sum(r.anx2026_score * r.char_count for r in results) / total_chars, 2)
    w_zhv3 = round(sum(r.zhv3_score * r.char_count for r in results) / total_chars, 2)
    w_neural = round(sum(r.neural_fused * r.char_count for r in results) / total_chars, 2)
    w_style = round(sum(r.style_risk * r.char_count for r in results) / total_chars, 2)
    w_ensemble = round(sum(r.ensemble_score * r.char_count for r in results) / total_chars, 2)

    high_chars = sum(r.char_count for r in results if r.risk_tier == "HIGH")
    med_chars = sum(r.char_count for r in results if r.risk_tier == "MEDIUM")

    cnki_est = round(((high_chars + 0.5 * med_chars) / total_chars) * 100.0, 2)
    return {
        "file": str(input_path),
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "models": {k: MODEL_SPECS[k] for k in detectors},
        "blacklist_file": str(blacklist_path),
        "summary": {
            "paragraph_count": len(results),
            "total_chars": total_chars,
            "anx2026_weighted_avg": w_anx,
            "zhv3_weighted_avg": w_zhv3,
            "neural_weighted_avg": w_neural,
            "style_risk_avg": w_style,
            "ensemble_weighted_avg": w_ensemble,
            "cnki_est_aigc_rate": cnki_est,
            "high_risk_char_ratio": round((high_chars / total_chars) * 100.0, 2),
            "medium_risk_char_ratio": round((med_chars / total_chars) * 100.0, 2),
            "high_risk_paragraphs": sum(1 for r in results if r.risk_tier == "HIGH"),
            "medium_risk_paragraphs": sum(1 for r in results if r.risk_tier == "MEDIUM"),
            "low_risk_paragraphs": sum(1 for r in results if r.risk_tier == "LOW"),
        },
        "paragraphs": [asdict(r) for r in results],
    }


def render_markdown_report(report: dict[str, Any], prev_report: dict[str, Any] | None = None) -> str:
    s = report["summary"]
    ps = prev_report["summary"] if prev_report else None

    def fmt_delta(curr: float, prev: float | None) -> str:
        if prev is None:
            return ""
        diff = curr - prev
        arrow = "↓" if diff < 0 else ("↑" if diff > 0 else "→")
        return f" ({arrow} {abs(diff):.2f}%)"

    lines = [
        "# 本地 AIGC 检测诊断报告（2025–2026 双引擎）",
        "",
        f"- **检测文件**：`{Path(report['file']).name}`",
        f"- **检测时间**：{report['timestamp']}",
        f"- **模型引擎**：`{'` + `'.join(report['models'].values())}` + 动态知网规则库",
        f"- **有效中文段落**：{s['paragraph_count']} 段（共 {s['total_chars']} 字）",
        "",
        "## 一、 全文核心指标总览",
        "",
        "| 指标 | 当前数值 | 说明 |",
        "| :--- | :---: | :--- |",
        f"| **模拟知网疑似 AIGC 率** | **{s['cnki_est_aigc_rate']:.2f}%**{fmt_delta(s['cnki_est_aigc_rate'], ps['cnki_est_aigc_rate'] if ps else None)} | 按字符加权（红标 100% + 黄标 50%），默认目标 < 15% |",
        f"| **双模型冲突感知融合分** | **{s['neural_weighted_avg']:.2f}%**{fmt_delta(s['neural_weighted_avg'], ps['neural_weighted_avg'] if ps else None)} | 2026 AnxForever ({s['anx2026_weighted_avg']:.2f}%) + 2025 zhv3 ({s['zhv3_weighted_avg']:.2f}%) |",
        f"| **综合风险分（神经+规则）** | **{s['ensemble_weighted_avg']:.2f}%**{fmt_delta(s['ensemble_weighted_avg'], ps['ensemble_weighted_avg'] if ps else None)} | 78% 神经融合 + 22% 动态知网风格规则 |",
        f"| **动态知网风格风险分** | {s['style_risk_avg']:.2f}%{fmt_delta(s['style_risk_avg'], ps['style_risk_avg'] if ps else None)} | 句长 CV + 黑名单套话 + 排比/破折号 |",
        f"| **段落分布** | 🔴 {s['high_risk_paragraphs']} 段 ({s['high_risk_char_ratio']:.1f}%) / 🟡 {s['medium_risk_paragraphs']} 段 ({s['medium_risk_char_ratio']:.1f}%) / 🟢 {s['low_risk_paragraphs']} 段 | 仅改红/黄段，绿段锁定不动 |",
        "",
        "## 二、 逐段检测明细",
        "",
        "| # | 章节 | 行号 | 字数 | 风险 | 综合分 | Anx2026 | zhv3 | 风格分 | 句长CV | 片段预览 |",
        "| :-: | :--- | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :--- |",
    ]
    tier_emoji = {"HIGH": "🔴 红标", "MEDIUM": "🟡 黄标", "LOW": "🟢 正常"}
    for p in report["paragraphs"]:
        cmark = " ⚠️" if p["conflict_flag"] else ""
        lines.append(
            f"| P{p['index']} | {p['section'][:14]} | L{p['line_no']} | {p['char_count']} | {tier_emoji[p['risk_tier']]}{cmark} | "
            f"**{p['ensemble_score']:.1f}%** | {p['anx2026_score']:.1f}% | {p['zhv3_score']:.1f}% | "
            f"{p['style_risk']:.1f}% | {p['sent_len_cv']:.2f} | {p['preview']} |"
        )
    lines.append("")

    flagged = [p for p in report["paragraphs"] if p["risk_tier"] in ("HIGH", "MEDIUM")]
    lines.append(f"## 三、 靶向改写诊断清单（共 {len(flagged)} 段需改写）")
    lines.append("")
    if not flagged:
        lines.append("🎉 所有段落均处于 🟢 正常区间，无需改写！")
    else:
        for p in sorted(flagged, key=lambda x: x["ensemble_score"], reverse=True):
            lines.append(
                f"### P{p['index']} [{tier_emoji[p['risk_tier']]}] {p['section']}（L{p['line_no']}，{p['char_count']} 字）"
            )
            lines.append(
                f"- **评分**：综合 `{p['ensemble_score']:.1f}%`（Anx2026 `{p['anx2026_score']:.1f}%` / zhv3 `{p['zhv3_score']:.1f}%` / 风格 `{p['style_risk']:.1f}%`）"
            )
            lines.append(
                f"- **节奏**：{p['sentence_count']} 句，均长 `{p['mean_sent_len']:.1f}` 字，CV=`{p['sent_len_cv']:.2f}`"
            )
            if p["style_flags"]:
                lines.append("- **命中规则**：" + "；".join(p["style_flags"]))
            else:
                lines.append("- **特征提示**：未命中显性黑名单，由神经模型深层句法/词频分布触发，请重构句法骨架并替换高概率修饰词。")
            lines.append("")

    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="de-aigc-loop local offline Chinese AIGC detector")
    parser.add_argument("input", type=Path, help="Input .md, .txt, or .docx file")
    parser.add_argument("--json-out", type=Path, default=None)
    parser.add_argument("--md-out", type=Path, default=None)
    parser.add_argument("--compare", type=Path, default=None)
    parser.add_argument(
        "--blacklist",
        type=Path,
        default=SKILL_ROOT / "memory" / "blacklist.json",
    )
    parser.add_argument("--models", nargs="+", choices=list(MODEL_SPECS.keys()), default=["anx2026", "zhv3"])
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--cpu", action="store_true")
    parser.add_argument("--include-en", action="store_true")
    args = parser.parse_args()

    device = pick_device(force_cpu=args.cpu)
    detectors = {k: NeuralDetector(k, MODEL_SPECS[k], device=device, offline=args.offline) for k in args.models}

    report = evaluate_document(args.input, detectors, blacklist_path=args.blacklist, zh_only=not args.include_en)
    prev_report = json.loads(args.compare.read_text(encoding="utf-8")) if args.compare else None

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    md_text = render_markdown_report(report, prev_report=prev_report)
    if args.md_out:
        args.md_out.parent.mkdir(parents=True, exist_ok=True)
        args.md_out.write_text(md_text, encoding="utf-8")

    s = report["summary"]
    print(
        f"[DONE] {args.input.name} | 段落={s['paragraph_count']} | 字数={s['total_chars']} | "
        f"模拟知网AI率={s['cnki_est_aigc_rate']:.2f}% | 融合神经={s['neural_weighted_avg']:.2f}% "
        f"(anx2026={s['anx2026_weighted_avg']:.2f}%, zhv3={s['zhv3_weighted_avg']:.2f}%) | "
        f"综合={s['ensemble_weighted_avg']:.2f}% | 红/黄/绿={s['high_risk_paragraphs']}/{s['medium_risk_paragraphs']}/{s['low_risk_paragraphs']}"
    )


if __name__ == "__main__":
    main()
