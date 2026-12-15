---
name: de-aigc-loop
description: >-
  Self-evolving Chinese academic writing and AIGC-rate reduction loop aligned
  with CNKI (知网) standards across all disciplines (humanities, social sciences,
  STEM, economics/management). Use when asked to write a low-AIGC academic paper
  or section from scratch, scan a draft (.md/.txt/.docx) for AIGC risk, rewrite
  flagged paragraphs to lower AIGC rate below a target threshold (default < 15%),
  or calibrate and evolve the rewriting rules using external CNKI/Zhuque feedback.
---

# Self-Evolving De-AIGC Academic Writing Loop (`de-aigc-loop`)

本 Skill 将 **「防 AI 写作生成 → 轻量本地离线双引擎检测 → 靶向改写 + 防反弹回滚 → 达标交付 → 复盘自进化」** 封装为全自动内循环，并支持通过外部权威检测结果（知网 / 腾讯朱雀）进行跨平台盲区校准与规则进化。

---

## 环境与核心文件位置

设 `<SKILL_DIR>` 为本 Skill 所在目录（例如 `.agents/skills/de-aigc-loop`）：

- **Python 运行环境**（默认 `<SKILL_DIR>/.venv/bin/python`，或通过环境变量 `AIGC_PYTHON` 指定）：
  需安装 `torch`、`transformers`、`safetensors`、`python-docx`、`huggingface-hub`（见 `pyproject.toml` / `requirements.txt`）。
- **本地模型缓存**（默认 `<SKILL_DIR>/.hf_cache`，可通过环境变量 `HF_HOME` 覆写）：
  首次运行前执行 `python scripts/download_models.py` 下载双轻量中文分类模型，后续全程离线运行（CPU 约 1–3 秒完成全篇检测）：
  - **2026 `AnxForever/chinese-ai-detector-bert`**（覆盖新一代大模型与人机混合润色边界）
  - **2025.06 `yuchuantian/AIGC_detector_zhv3`**（ICLR MPU 架构，覆盖 DeepSeek-V3 / Qwen2.5 / GPT-4）
- **核心脚本**：
  - `scripts/detect.py`：离线双引擎冲突感知融合检测器 + 动态加载 `memory/blacklist.json` 的知网风格特征诊断
  - `scripts/loop_guard.py`：防反弹逐段合并（`merge`）、顽固段 Best-of-K 双模型优选（`select`）、本地进化样本抽取（`evolve`）、外部报告校准导入（`calibrate`）
  - `scripts/download_models.py`：双模型权重一键下载（支持 `hf-mirror.com` 自动回退）
- **自进化记忆库**（每次执行前必读、完成后必更）：
  - `memory/write_rules.md`：当前生效的低 AI 率生成与改写铁律
  - `memory/blacklist.json`：动态黑名单（高危句式模板 + 致敏 AI 学术套词，直接驱动 `detect.py`）
  - `memory/cases.jsonl`：已验证的正负改写范例库（Few-Shot 参考）
  - `memory/evolution_log.md`：进化版本日志

---

## 铁律护栏（全学科通用 · 严禁违背）

1. **学术书面语底线**：适用于社科、人文、理工、经管等全学科论文。**严禁使用口语、网络热词、大白话来换取低 AI 率**；所有句子必须保持规范、平实、严谨的中文期刊/学位论文书面语风格。
2. **学术要素零丢失**：严禁删改或扭曲任何核心论点、实验数据、数学公式（LaTeX）、图表编号、专业术语、文献作者/书名及引用角标（如 `[^1]`、`[1]`）。
3. **绿标锁定原则**：首轮检测后，所有 🟢 正常段落（综合分 < 35% 且 `zhv3` < 60%）**直接锁定不改动**，仅对 🔴 红标和 🟡 黄标段落做靶向重构。
4. **防反弹回滚原则**：每轮改写后必须调用 `loop_guard.py merge` 逐段比对；若某一段改后分数不降反升，自动回滚至更低分版本，并记录为反面教训。

---

## 六步端到端全自动 Loop 执行规程

### Step 0 · 写前读记忆（Pre-Writing Guard）
在**生成任何新论文/章节**或**开始改写初稿**之前，必须先读取：
1. `memory/write_rules.md`（掌握当前生效的高效降 AI 写作法与禁区）；
2. `memory/blacklist.json`（避开已验证的高危词句）；
3. `memory/cases.jsonl` 中最近或降幅最高的 3–5 条正负样本。

### Step 1 · 生成初稿或接入已有稿件
- **场景 A（从零生成低 AI 率文章）**：先按 `write_rules.md` 直接生成符合学术规范的 `v0_draft.md`（从源头打破 AI 高危骨架，而非先写高 AI 味初稿再返工）。
- **场景 B（接入已有稿件 `.md` / `.txt` / `.docx`）**：复制至工作目录 `runs/<task_name>/v0_draft.md`（不破坏原始文件，待终稿确认后再按需同步）。

### Step 2 · 本地离线快检
在本地离线运行：
```bash
python <SKILL_DIR>/scripts/detect.py \
  <draft_path> --offline \
  --json-out <run_dir>/v0_report.json \
  --md-out <run_dir>/v0_report.md
```
**默认达标线（除非用户另行指定）**：
- 模拟知网疑似 AIGC 率（`cnki_est_aigc_rate`） **< 15%**；
- 🔴 红标段落数 **= 0**（或占比 < 5%）；
- 通过学术书面语与要素保真审查。

若首稿已达标，直接跳至 **Step 5**；否则进入 **Step 3**。

### Step 3 · 靶向重构改写（仅动红/黄段落）
读取诊断报告中标记为 🔴 红标与 🟡 黄标的段落及其触发特征，逐段重构：
- 将 300 字以上的多点综述长段拆解为 120–190 字的单点聚焦段落，控制平均句长在 30–50 字并保持自然起伏；
- 清除 `blacklist.json` 中命中的模板句式与高频大模型修饰词；
- 打破连续“三元并列顿号（A、B与C）”与 3 段以上工整分号排比，去掉段尾模板化升华句；
- 对顽固段可一次拟定 2–3 个不同句法结构的候选方案，通过 `loop_guard.py select` 双模型打分择优；
- 输出下一轮候选稿 `v{k}_cand.md`（保持段落数和标题结构一致，便于 `loop_guard.py merge` 精确逐段对齐）。

### Step 4 · 复测与防反弹自动合并（最多 4 轮内循环）
1. 对候选稿跑复测：
   ```bash
   python <SKILL_DIR>/scripts/detect.py \
     <run_dir>/v{k}_cand.md --offline \
     --compare <run_dir>/v{k-1}_report.json \
     --json-out <run_dir>/v{k}_cand_report.json
   ```
2. 执行逐段防反弹合并，产出本轮最优稿 `v{k}_best.md`：
   ```bash
   python <SKILL_DIR>/scripts/loop_guard.py merge \
     --prev-doc <run_dir>/v{k-1}_best.md \
     --prev-report <run_dir>/v{k-1}_report.json \
     --curr-doc <run_dir>/v{k}_cand.md \
     --curr-report <run_dir>/v{k}_cand_report.json \
     --out-doc <run_dir>/v{k}_best.md \
     --out-summary <run_dir>/v{k}_merge.json
   ```
3. 对合并后的 `v{k}_best.md` 跑确认检测得到 `v{k}_report.json` / `v{k}_report.md`。
4. 若仍未达标且轮次 < 4，自动回到 **Step 3** 继续针对剩余红/黄段迭代；一旦达标立即进入 **Step 5**。

### Step 5 · 验收与终稿交付
交付前执行最终学术体检：
- 核对公式、引用角标、人名/数据、章节标题无丢失；
- 抽查改写段落无口语化、无逻辑断层；
- 向用户交付终稿文件（`.md` / `.docx`）及从 `v0` 到 `v_final` 的逐轮降幅汇总表。

### Step 6 · 自动复盘与 Skill 自进化（Reflect & Evolve）
每次跑完完整 Loop 后，执行进化命令，将本轮实战经验沉淀回 `memory/`：
```bash
python <SKILL_DIR>/scripts/loop_guard.py evolve \
  --before-report <run_dir>/v0_report.json \
  --after-report <run_dir>/v_final_report.json \
  --merge-logs <run_dir>/v1_merge.json \
  --task-label "<主题或学科标签>"
```
随后审查抽出的正例与反弹负例：
- 若发现新的反复拉高 AI 率的句式/词汇，补充进 `memory/blacklist.json`；
- 若提炼出可迁移的新写作技巧，精炼更新 `memory/write_rules.md`；
- 在 `memory/evolution_log.md` 记下一条带版本号的进化记录。

---

## 外部权威校准协议（知网 / 腾讯朱雀反馈进化）

当终稿送检**知网官方 AIGC 检测**或**腾讯朱雀 AI 检测**后仍有局部标红段落时，可执行外校准：
```bash
python <SKILL_DIR>/scripts/loop_guard.py calibrate \
  --source cnki \
  --flagged-file <flagged.txt>
```
脚本会自动用本地双模型复检这些段落，定位 **“外网红但本地绿”的漏检盲区**，提取高频共现句式写入 `memory/blacklist.json`（标记来源并赋予更高权重），随后据此更新 `memory/write_rules.md` 并对标红段落开展新一轮靶向改写。
