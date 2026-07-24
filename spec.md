# ScaleGen — Output Specification

## Overview

The pipeline produces four distinct JSON output files. Every question passes through structural validation and quality gates before being written. All files are lists of dicts and are written atomically (temp file → `os.replace`) by the orchestrator. Corrupt existing files are **not** silently wiped on append.

---

## Pipeline Flow & Data Contract

```
BRAINSTORM output  →  [Visual Split]  →  GENERATE QUESTIONS input
                                               ↓
                                     GENERATE QUESTIONS output
                                     {question, options[4], correct_answer_index}
                                               ↓
                               Python validates MCQ shape + captures index
                                               ↓
                             ANSWER WITH EXPLANATION input (STRIPPED)
                             {question, options[4]}  ← NO correct_answer_index
                                               ↓
                                    ANSWER WITH EXPLANATION output
                                    {llm_correct_answer_index, explanation,
                                     fatal_flaws_found, flaw_details}
                                               ↓
                               [Consensus Validation: gen_index == ans_index?]
                                               ↓ (match)
                                    FINAL POLISH input (STRIPPED)
                                    {question, options[4], explanation}
                                               ↓
                                      FINAL POLISH output
                                      {polished_question, polished_options[4],
                                       polished_explanation}
                                               ↓
                              Python validates polish + option-order check
                              Merge PROTECTED metadata
                                               ↓
                                        questions.json
```

Failures that do not produce a reliable production question are routed to quarantine files (never silently dropped, except brainstorm LLM errors which remain retryable on resume).

### Key Data Rules

| Rule | Detail |
|------|--------|
| `options` is always an array | `["...", "...", "...", "..."]` — never an object with A/B/C/D keys |
| Exactly 4 non-empty unique options | Enforced in Python before save |
| `correct_answer_index` is 0-based | Integer `0`, `1`, `2`, or `3` |
| Generator and Answerer both use 0-based index | Must be identical integers for consensus gate to pass |
| Polisher MUST NOT reorder `options` | Pure reorders (same texts, different order) are rejected |
| Protected metadata is Python-only | `correct_answer_index`, `block_id`, `difficulty_level`, `source_chapter` are never sent to polish |
| Answer gate is consensus | Same-model agreement, not absolute ground truth |

---

## Resume behavior

`state.json` → `started.completed_block_ids` stores durable per-block progress.

- On restart of the same unfinished subject, completed blocks are skipped.
- Brainstorm LLM failures are **not** marked complete (retry on resume).
- Empty brainstorm results are failure-quarantined and marked complete.
- When every subject is in `finished`, the pipeline exits (does not restart the first subject).

---

## 1. `output/questions.json`

Main production dataset. Contains fully validated, polished questions that have passed all stages and structural gates.

### Schema

```json
[
  {
    "question":            "Gene flow is a movement of genetic material...",
    "options":             ["...", "...", "...", "..."],
    "correct_answer_index": 3,
    "explanation":         "Gene flow refers to...",
    "subject":             "Biology",
    "Grade":               12,
    "chapter":             "Unit 1",
    "sub_chapter":         "Introduction to Biology",
    "difficulty_level":    6,
    "block_id":            1482
  }
]
```

### Field Reference

| Field | Type | Source | Description |
|-------|------|--------|-------------|
| `question` | `str` | FINAL POLISH → `polished_question` | LaTeX-formatted MCQ stem |
| `options` | `list[str]` (len=4) | FINAL POLISH → `polished_options` | Answer choices (order preserved) |
| `correct_answer_index` | `int` (0–3) | PROTECTED (from Generator) | Position of the correct option in `options` |
| `explanation` | `str` | FINAL POLISH → `polished_explanation` | Educational rationale |
| `subject` | `str` | Derived from `subject_string` / `source_chapter` | e.g. `"Biology"` |
| `Grade` | `int` | Derived from `subject_string` / `source_chapter` | e.g. `9` (not `"09"`) |
| `chapter` | `str` | Derived from `source_chapter` | Unit / topic heading |
| `sub_chapter` | `str` | Derived from `source_chapter` | Subtopic |
| `difficulty_level` | `int` (1–15) | PROTECTED (from BRAINSTORM) | Cognitive difficulty level |
| `block_id` | `int` or `str` | PROTECTED | Original textbook block identifier |

---

## 2. `output/quarantined_visual_questions.json`

Stores blueprints that require a visual asset. Routed by the Visual Split after BRAINSTORM.

---

## 3. `output/quarantined_questions_unknown_answer.json`

Stores questions where Generator and Answerer disagree on the correct index (consensus failure).

Also stores `source_chapter` and `difficulty_level` when available.

---

## 4. `output/quarantined_failed_questions.json`

Stores schema failures, fatal flaws, empty polish, option reorders, LLM/parse errors (except retryable brainstorm failures which are also recorded but not marked complete).

### Schema

```json
[
  {
    "reason": "empty_or_invalid_question",
    "stage": "GENERATE QUESTIONS",
    "block_id": 0,
    "source_chapter": "biology_09_Unit_1_Introduction_to_Biology",
    "difficulty_level": 3,
    "question": "",
    "options": [],
    "blueprint": {},
    "details": null
  }
]
```

---

## Prompt Architecture (`main-prompt.json`)

The base prompt is a 3-dict JSON list. Agents dynamically append a 4th dict (Index 3).

| Index | Owner | Changes when | Contents |
|-------|-------|-------------|----------|
| 0 | Static | Never | `system_information`, `universal_rules`, `action_protocols` |
| 1 | Orchestrator | Subject changes | `subject_string`, `subject_name`, `euee_examination_rules_for_subject`, `Table of contents` |
| 2 | Orchestrator | Group changes | `Target_blocks` |
| 3 | Agent | Every LLM call | `{"AGENT_NAME": { ...input data... }}` |

---

## Summary

| File | Purpose | Written when |
|------|---------|-------------|
| `questions.json` | Production dataset | Stage 4 success + validation + merge |
| `quarantined_visual_questions.json` | Visual asset backlog | Visual Split (after Stage 1) |
| `quarantined_questions_unknown_answer.json` | Consensus mismatch log | Answer disagreement |
| `quarantined_failed_questions.json` | Schema / fatal / stage failures | Validation or stage failures |
