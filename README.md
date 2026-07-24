# 🎓 ScaleGen: Autonomous Educational Multi-Agent Pipeline

![License](https://img.shields.io/badge/license-MIT-blue.svg)
![Status](https://img.shields.io/badge/status-active-success.svg)
![Python](https://img.shields.io/badge/python-3.12+-blue.svg)

ScaleGen is a highly structured, autonomous multi-agent pipeline designed to generate high-quality, perfectly calibrated educational assessments (EUEE format) from raw textbook source materials. It utilizes a synchronized 4-stage agent architecture to Brainstorm, Generate, Audit, and Polish educational content — with integrated quality-gate splits at every boundary.

---

## 🏗️ Architecture & Workflow

The pipeline operates on a **Template-Injection** architecture where dynamic state, rulesets, and curriculum taxonomies are safely injected at runtime into a base JSON prompt (Indices 0–2). Each agent appends its own command as Index 3.

### Full Pipeline Flow

```
Block
  │
  ▼
[Stage 1] BRAINSTORM
  │   → Generates N blueprints per block
  │
  ├─── visual == true  ───────────────────► quarantined_visual_questions.json
  │
  └─── visual == false ───► [Stage 2] GENERATE QUESTIONS
                                │   → question + options[4] + correct_answer_index
                                │     (correct_answer_index is captured by Python)
                                │
                            [Stage 3] ANSWER WITH EXPLANATION (Blind Auditor)
                                │   → llm_correct_answer_index + explanation
                                │     (correct_answer_index is STRIPPED before this call)
                                │
                    ┌──── Mismatch ───────────────────────────────────────────────────┐
                    │    gen_index ≠ ans_index                                        │
                    │                                           quarantined_questions_unknown_answer.json
                    │
                    └──── Match ──────► [Stage 4] FINAL POLISH
                                            │   → polished_question
                                            │   → polished_options (ORDER PRESERVED)
                                            │   → polished_explanation
                                            │
                                        [Python Merge]
                                            │   stitches in protected metadata:
                                            │   correct_answer_index, block_id,
                                            │   difficulty_level, source_chapter
                                            │
                                            ▼
                                        questions.json
```

### The 4 Agents

1. 🧠 **Brainstormer (`agents/brainstorm.py`)**
   - Analyzes a raw textbook block (by `block_id`).
   - Maps content to the official curriculum taxonomy.
   - Outputs a list of question blueprints with difficulty, visual flag, and source chapter.

2. ✍️ **Generator (`agents/generate.py`)**
   - Receives one non-visual blueprint.
   - Drafts the formal question stem and exactly 4 options.
   - Generates EUEE-style distractors (Near-Miss, inverted relationships, etc.).
   - Assigns `correct_answer_index` (integer 0–3).

3. 🕵️ **Answerer / Blind Auditor (`agents/answer.py`)**
   - Receives the question + options **without** `correct_answer_index`.
   - Independently solves the question using only the source textbook block.
   - Flags `fatal_flaws_found` for broken/ambiguous questions.
   - Outputs `llm_correct_answer_index` + full educational `explanation`.

4. ✨ **Polisher (`agents/polish.py`)**
   - Receives **only** `question`, `options`, `explanation` — never protected metadata.
   - Enforces LaTeX formatting, grammatical symmetry, and MoE exam tone.
   - **MUST NOT reorder options** — `correct_answer_index` is positionally locked.

### Quality Gates (Python Logic)

| Gate | Condition | Action |
|------|-----------|--------|
| **Visual Split** | `blueprint.visual == True` | → `quarantined_visual_questions.json` |
| **MCQ schema** | empty stem / ≠4 options / bad index / duplicates | → `quarantined_failed_questions.json` |
| **Fatal Flaw** | `answerer.fatal_flaws_found == True` | → `quarantined_failed_questions.json` |
| **Answer Mismatch** | generator index ≠ answerer index (consensus) | → `quarantined_questions_unknown_answer.json` |
| **Polish integrity** | empty polish / reorder / empty explanation | → `quarantined_failed_questions.json` |
| **Merge & Save** | All gates passed | → `questions.json` with protected metadata stitched in |

---

## 📂 Repository Structure

```text
├── main.py                  # Entry point. Continuously iterates through all subjects
├── orchestrator.py          # Full pipeline controller: splits, validation, merge, save
├── main-prompt.json         # The master base prompt (3 dicts: Index 0, 1, 2)
├── state.json               # Flat schema file used for tracking execution state
├── agents/                  # Individual agent logic and LLM call stubs
│   ├── brainstorm.py        # Stage 1 — Blueprint generation
│   ├── generate.py          # Stage 2 — MCQ generation
│   ├── answer.py            # Stage 3 — Blind audit + explanation
│   └── polish.py            # Stage 4 — LaTeX formatting + localization
├── config/                  # Static system configurations
│   ├── calibration-rules.json  # 15-Level cognitive difficulty rubric
│   ├── chapters.json           # Hierarchical curriculum mapping
│   └── master-rules.json       # Subject-specific exam rules (EUEE framework)
├── data/input/              # Raw data sources
│   ├── list_of_files.json   # Queue of subjects to process
│   └── master_atomic.json   # Extracted textbook blocks
└── output/                  # Generated outputs
    ├── questions.json                        # Production-ready validated questions
    ├── quarantined_visual_questions.json     # Blueprints requiring visual assets
    ├── quarantined_questions_unknown_answer.json  # Answer-mismatch quality log
    └── quarantined_failed_questions.json     # Schema / fatal / stage failures
```

---

## 🗂️ Output File Schemas

### `output/questions.json`
```json
{
  "question": "...",
  "options": ["...", "...", "...", "..."],
  "correct_answer_index": 2,
  "explanation": "...",
  "subject": "Biology",
  "Grade": 12,
  "chapter": "evolution",
  "sub_chapter": "gene_flow",
  "difficulty_level": 7,
  "block_id": 1482
}
```

### `output/quarantined_visual_questions.json`
```json
{
  "block_id": 1482,
  "source_chapter": "biology_12_evolution_gene_flow",
  "question_content": "...",
  "difficulty_level": 5,
  "visual": true,
  "visual_location": "question"
}
```

### `output/quarantined_questions_unknown_answer.json`
```json
{
  "question": "...",
  "options": ["...", "...", "...", "..."],
  "generator_correct_answer_index": 1,
  "llm_correct_answer_index": 3,
  "block_id": 392
}
```

---

## 📲 Telegram Tracker (@scalegen300k_bot)

Set these in `.env`:

```bash
TELEGRAM_BOT_TOKEN=...
TELEGRAM_CHAT_ID=...   # your personal chat id (open the bot and tap Start first)
```

While the pipeline runs (`python3 main.py` or `python3 tester.py`), the bot pushes:

- saved questions
- answer-mismatch quarantines
- visual quarantines
- per-block summaries + subject start/finish

You can also message the bot:

| Command | What it shows |
|---------|----------------|
| `/stats` | Session + on-disk counts |
| `/status` | Live agent / block progress |
| `/blocks` | Questions saved per block |
| `/last` | Last saved / quarantined items |
| `/help` | Command list |

## 🚀 How It Works

1. **Initialization**: `main.py` pulls the next unfinished subject from `data/input/list_of_files.json` and initializes `state.json`.
2. **Context Injection**: `orchestrator.py` injects Subject rules (Index 1) and Block content (Index 2) into the base prompt loaded from `main-prompt.json`.
3. **Execution Loop**: For every block, the orchestrator triggers all 4 agents sequentially. Each agent appends its command as Index 3 and makes its LLM call.
4. **Quality Gates**: Python logic performs the Visual Split after Stage 1 and the Answer Validation after Stage 3 — routing failures to the appropriate quarantine file.
5. **Protected Merge**: After Stage 4, Python stitches `correct_answer_index`, `block_id`, `difficulty_level`, and `source_chapter` back into the final record before saving to `questions.json`.
6. **State Tracking / Resume**: Progress is tracked in `state.json`. Completed blocks are stored in `started.completed_block_ids` and skipped on restart of the same unfinished subject.

---

## 🛠️ Getting Started

```bash
# Clone the repository
git clone https://github.com/leighkun147/scale-gen-chache.git

# Navigate to directory
cd scale-gen-chache

# Install dependencies
pip install -r "requirement.txt "

# Run the pipeline
python3 main.py
```
