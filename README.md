# 🎓 ScaleGen: Autonomous Educational Multi-Agent Pipeline

![License](https://img.shields.io/badge/license-MIT-blue.svg)
![Status](https://img.shields.io/badge/status-active-success.svg)
![Python](https://img.shields.io/badge/python-3.12+-blue.svg)

ScaleGen is a highly structured, autonomous multi-agent pipeline designed to generate high-quality, perfectly calibrated educational assessments (EUEE format) from raw textbook source materials. It utilizes a synchronized 4-stage agent architecture to Brainstorm, Generate, Audit, and Polish educational content.

---

## 🏗️ Architecture & Workflow

The pipeline operates on a robust "Template-Injection" architecture where dynamic state, rulesets, and curriculum taxonomies are safely injected at runtime. 

### The 4-Agent Pipeline
The core of the system is the sequential agent execution loop:

1. 🧠 **Brainstormer (`agents/brainstorm.py`)** 
   - Analyzes raw textbook blocks.
   - Maps content to the official curriculum taxonomy.
   - Proposes distinct, testable question angles with varying cognitive difficulty (Levels 1-15).

2. ✍️ **Generator (`agents/generate.py`)**
   - Takes the proposed angles from the Brainstormer.
   - Drafts the formal question text and options (A, B, C, D).
   - Generates perfectly calibrated distractors (e.g., Near-Miss, common calculation errors).

3. 🕵️ **Answerer / Blind Auditor (`agents/answer.py`)**
   - Acts as a blind auditor. Receives the drafted question *without* the correct answer.
   - Attempts to solve the question using only standard high school logic and the source text.
   - Flags any "Fatal Flaws" (e.g., ambiguous wording, multiple correct answers, impossible math).

4. ✨ **Polisher (`agents/polish.py`)**
   - Reviews the Generator's draft and the Answerer's audit report.
   - Fixes all flagged flaws and enforces strict formatting standards (e.g., LaTeX for math).
   - Writes a detailed educational rationale explaining *why* the correct answer is right and *why* each distractor is wrong.

---

## 📂 Repository Structure

```text
├── main.py                  # Entry point. Continuously iterates through all subjects
├── orchestrator.py          # Dispatches block groups and manages the 4-agent loop
├── main-prompt.json         # The master 4-dictionary JSON prompt base
├── state.json               # Flat schema file used for tracking execution state
├── agents/                  # Individual agent logic and dynamic prompt injectors
│   ├── brainstorm.py
│   ├── generate.py
│   ├── answer.py
│   └── polish.py
├── config/                  # Static system configurations
│   ├── calibration-rules.json # 15-Level cognitive difficulty rubric
│   ├── chapters.json        # Hierarchical curriculum mapping
│   └── master-rules.json    # Subject-specific exam rules
└── data/input/              # Raw data sources
    ├── list_of_files.json   # Queue of subjects to process
    └── master_atomic.json   # Extracted textbook blocks
```

---

## 🚀 How It Works

1. **Initialization**: `main.py` starts the process by pulling the next unfinished subject from `data/input/list_of_files.json` and initializing `state.json`.
2. **Context Injection**: `orchestrator.py` injects the Subject rules (Index 1) and Block content (Index 2) into the `main-prompt.json`.
3. **Execution Loop**: For every single block, the orchestrator triggers the 4 agents in sequence. Each agent dynamically appends its specific instructions (Index 3) to the prompt and executes its LLM call.
4. **State Tracking**: Every single step is securely tracked in `state.json`. If the pipeline crashes, it can seamlessly resume from the exact block and agent where it left off.

---

## 🧠 The `main-prompt.json` Architecture

The prompt provided to the LLMs is a highly structured, strict JSON list of 4 dictionaries:
- **Index 0 (Static Base)**: System execution instructions, the agent role navigation map, and the 15-level calibration rubric.
- **Index 1 (Subject Context)**: Changes once per subject. Contains the curriculum taxonomy and subject-specific exam rules.
- **Index 2 (Target Blocks)**: Changes once per group. Contains the raw textbook content blocks.
- **Index 3 (Active Command)**: Changes every LLM call. Dynamically injected by the specific agent (`brainstorm.py`, `generate.py`, etc.) containing its unique task target or the previous agent's output.

---

## 🛠️ Getting Started

```bash
# Clone the repository
git clone https://github.com/leighkun147/scale-gen-chache.git

# Navigate to directory
cd scale-gen-chache

# Run the pipeline
python3 main.py
```
