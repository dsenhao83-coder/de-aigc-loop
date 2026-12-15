<p align="center">
  <img src="assets/hero-banner.jpg" alt="de-aigc-loop hero banner" width="100%" />
</p>

# de-aigc-loop

> **自进化中文学术写作与降 AIGC 率 Agent Skill（对标知网标准 · 离线双引擎 · 全学科适用）**  
> *A Self-Evolving Agent Skill for Low-AIGC Chinese Academic Writing & CNKI-Aligned Risk Reduction*

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%20%7C%203.12-green.svg)](pyproject.toml)
[![Offline Dual-Engine](https://img.shields.io/badge/Detector-Anx2026%20%2B%20zhv3%20Offline-orange.svg)](#核心特性)
[![Agent Skill](https://img.shields.io/badge/Standard-Agent%20SKILL.md-purple.svg)](SKILL.md)

`de-aigc-loop` 是一个面向 AI 编程/写作智能体（支持 **Antigravity、Claude Code、Codex、Cursor** 等读取 `SKILL.md` 的 Agent 框架）的**自进化中文学术写作闭环技能**。它将 **写前规则约束、本地轻量离线双引擎检测、防反弹逐段合并、顽固段 Best-of-K 优选** 与 **记忆库自进化** 整合为一套可复用的工程流水线，帮助研究者在**严守规范学术书面语底线**、**不丢失公式/数据/引用**的前提下，将中文论文疑似 AIGC 率稳定压降至 `< 15%`。

---

## 核心架构与自进化闭环

<p align="center">
  <img src="assets/architecture-loop.jpg" alt="de-aigc-loop self-evolving closed-loop architecture" width="100%" />
</p>

<details>
<summary>展开查看 Mermaid 文本流程图</summary>

```mermaid
flowchart LR
    M[(memory/ 自进化记忆库<br/>write_rules.md / blacklist.json<br/>cases.jsonl / evolution_log.md)]
    S0["Step 0: 写前读记忆<br/>加载铁律与正负范例"]
    S1["Step 1: 生成初稿 / 接入稿件<br/>.md / .txt / .docx"]
    S2["Step 2: 离线双引擎快检<br/>Anx2026 + zhv3 + 动态风格规则"]
    S3["Step 3: 靶向重构改写<br/>绿标锁定 · 仅动红/黄段 · Best-of-K"]
    S4["Step 4: 防反弹自动合并<br/>loop_guard.py merge 逐段择优"]
    S5["Step 5: 学术体检与交付<br/>零要素丢失 · 达标 < 15%"]
    S6["Step 6: 复盘自进化<br/>evolve / 外部知网朱雀 calibrate"]

    M --> S0 --> S1 --> S2
    S2 -->|未达标| S3 --> S4 --> S2
    S2 -->|达标 < 15%| S5 --> S6 --> M
```

</details>

---

## 核心特性

- **双轻量中文神经引擎 + 动态知网风格规则（全程本地离线）**
  - **2026 `AnxForever/chinese-ai-detector-bert`**：覆盖 DeepSeek / Gemini / GPT / Claude 及人机混合润色边界；
  - **2025.06 `yuchuantian/AIGC_detector_zhv3`**：基于 ICLR MPU 架构，覆盖 DeepSeek-V3 / Qwen2.5 / GPT-4；
  - **动态规则黑名单（`memory/blacklist.json`）**：实时统计句长变异系数（Burstiness CV）、高危 AI 套词、工整三元并列与破折号插叙，支持随实测自动扩充；
  - **极速离线推理**：无大基座模型依赖，普通笔记本 CPU 仅需 **1–3 秒**即可输出全篇逐段诊断报告（JSON + Markdown）。
- **四条硬核防线（Guardrails）**
  1. **学术书面语底线**：绝不靠口语、网络热词或“AI 降重体”碎句换低分，保持中文核心期刊/学位论文端庄表达；
  2. **学术要素零丢失**：完整保留 LaTeX 公式、实验数据、图表编号、专业术语与文献引用角标；
  3. **绿标锁定（Green-Lock）**：低风险段落一经确认即锁定不动，避免无意义改动破坏文风；
  4. **防反弹回滚（Anti-Regression Merge）**：`loop_guard.py merge` 逐段比对前后得分，任何改写导致分数上升的段落自动回滚并沉淀为反面教训。
- **顽固段 Best-of-K 优选（`loop_guard.py select`）**：针对个别高顽固段落，一次生成多个不同句法骨架的候选改写，本地双模型秒级并行打分择优。
- **跨平台外部校准（`loop_guard.py calibrate`）**：支持导入知网官方或腾讯朱雀检测中“外网红、本地绿”的漏检段落，自动抽取高频句式写回黑名单，持续缩小本地与商业平台的盲区。

---

## 跨学科实测效果（脱敏基准）

<p align="center">
  <img src="assets/benchmark-guardrails.jpg" alt="de-aigc-loop cross-disciplinary benchmark and four guardrails" width="100%" />
</p>

| 测试场景 | 规模 | 初始模拟知网 AI 率 | 终稿模拟知网 AI 率 | 降幅 | 关键进化沉淀 |
| :--- | :---: | :---: | :---: | :---: | :--- |
| 人文社科长文（v1.0） | ~10,000 字 | 91.05% | **9.57%** | **-81.48%** | 华丽 AI 书面套词反弹黑名单 |
| 教育/信息行为短论文（v1.1） | ~3,500 字 | 79.32% | **12.68%** | **-66.64%** | 引入 2026 双引擎与 Best-of-K 优选 |
| 计算机/软件工程论文（v1.3） | ~4,300 字 | 97.74% | **11.02%**（0 红标） | **-86.72%** | 理工科单点聚焦段 + 去段尾升华句范式 |

---

## 快速开始

### 1. 克隆仓库并安装依赖

推荐使用 `uv`（或标准 `python -m venv` + `pip`）：

```bash
git clone https://github.com/dsenhao83-coder/de-aigc-loop.git
cd de-aigc-loop

# 方式 A：使用 uv（推荐）
uv venv --python 3.12
source .venv/bin/activate
uv pip install -r requirements.txt

# 方式 B：使用标准 pip
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. 下载轻量本地检测模型（仅需一次，支持国内镜像自动回退）

```bash
python scripts/download_models.py
```

模型默认缓存至仓库内 `.hf_cache/`（也可通过设置环境变量 `HF_HOME=/your/cache/path` 指定其他目录）。下载完成后即可全程断网离线运行。

### 3. 接入 AI Agent 作为 Skill 使用

将本仓库目录放置到你的 Agent 技能目录中即可自动发现并调用（无需修改代码）：

- **Antigravity**：放到工作区 `.agents/skills/de-aigc-loop/` 或全局 `~/.gemini/antigravity/skills/de-aigc-loop/`
- **Claude Code / Cursor / Codex 等**：放到对应项目的 skills 目录并加载 `SKILL.md`

之后直接在对话中向 Agent 下达指令，例如：
- *“使用 `de-aigc-loop` 帮我检测 `draft.docx` 的 AIGC 风险，并把标红段落降到 15% 以下。”*
- *“结合 `de-aigc-loop` 从零起草一篇约 4500 字的中文学术论文，确保低 AIGC 率且保持严谨学术书面语。”*

---

## 命令行工具参考

### 1. 离线双引擎检测（`scripts/detect.py`）

支持 `.md`、`.txt`、`.docx` 三种输入格式：

```bash
python scripts/detect.py path/to/draft.docx --offline \
  --json-out runs/demo/v0_report.json \
  --md-out runs/demo/v0_report.md
```

复测并与上一轮报告对比降幅：

```bash
python scripts/detect.py runs/demo/v1_cand.md --offline \
  --compare runs/demo/v0_report.json \
  --json-out runs/demo/v1_cand_report.json \
  --md-out runs/demo/v1_cand_report.md
```

### 2. 防反弹逐段合并（`loop_guard.py merge`）

```bash
python scripts/loop_guard.py merge \
  --prev-doc runs/demo/v0_draft.md \
  --prev-report runs/demo/v0_report.json \
  --curr-doc runs/demo/v1_cand.md \
  --curr-report runs/demo/v1_cand_report.json \
  --out-doc runs/demo/v1_best.md \
  --out-summary runs/demo/v1_merge.json
```

### 3. 顽固段 Best-of-K 双模型优选（`loop_guard.py select`）

准备候选 JSON（`{"P1": ["候选改写1", "候选改写2", "候选改写3"]}`）：

```bash
python scripts/loop_guard.py select \
  --candidates runs/demo/candidates.json \
  --out runs/demo/selected.json
```

### 4. 自动复盘与自进化（`loop_guard.py evolve`）

```bash
python scripts/loop_guard.py evolve \
  --before-report runs/demo/v0_report.json \
  --after-report runs/demo/v_final_report.json \
  --merge-logs runs/demo/v1_merge.json \
  --task-label "计算机/软件工程论文"
```

### 5. 外部知网 / 腾讯朱雀盲区校准（`loop_guard.py calibrate`）

将外部官方平台标红的段落保存为 `flagged.txt`（空行分段）：

```bash
python scripts/loop_guard.py calibrate \
  --source cnki \
  --flagged-file runs/demo/flagged.txt
```

---

## 目录结构

```text
de-aigc-loop/
├── SKILL.md                  # Agent Skill 核心规程与 6 步闭环协议
├── README.md                 # 项目说明文档
├── pyproject.toml            # Python 项目元数据与依赖声明
├── requirements.txt          # pip 依赖清单
├── LICENSE                   # MIT 开源协议
├── assets/                   # README 视觉插图资源
│   ├── hero-banner.jpg       # 仓库顶部 Hero Banner
│   ├── architecture-loop.jpg # 6 步自进化闭环与外部校准架构图
│   └── benchmark-guardrails.jpg # 跨学科基准与四重防线可视化
├── scripts/
│   ├── detect.py             # 离线双引擎检测器（Anx2026 + zhv3 + 动态规则）
│   ├── loop_guard.py         # 防反弹合并 / Best-of-K 优选 / 自进化 / 外部校准
│   └── download_models.py    # 轻量模型一键下载（自动回退 hf-mirror）
└── memory/                   # 自进化持久化记忆库
    ├── write_rules.md        # 当前生效的 15 条低 AIGC 学术写作铁律（v1.3）
    ├── blacklist.json        # 动态高危句式与 AI 学术套词黑名单
    ├── cases.jsonl           # 脱敏跨学科正负改写范例库
    └── evolution_log.md      # 版本演进与基准测试日志
```

---

## 学术诚信与使用声明

本项目旨在帮助研究者与学生**改善人工智能辅助写作过程中常见的模板化表达、套话堆砌与句法单调问题**，提升中文学术写作的逻辑清晰度与规范表达质量。请务必在遵守所在高校、期刊及学术机构学术规范的前提下合理使用，所有核心论点、实验数据与文献考证均应由作者独立负责核验。

## License

MIT License. See [LICENSE](LICENSE) for details.
