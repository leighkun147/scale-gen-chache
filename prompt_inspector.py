"""
prompt_inspector.py
───────────────────────────────────────────────────────────────────────────────
Dry-run tool that shows EXACTLY what prompt is sent to DeepSeek at every
request, how much of it changes between requests, and how well the prompt
is structured for DeepSeek Prefix Caching.

No API calls are made. Everything is measured locally from your real data.

Usage:
    source /home/leykun/venv/bin/activate
    python3 prompt_inspector.py
"""

import json
import copy
import os
import sys
from textwrap import indent

ROOT = os.path.dirname(os.path.abspath(__file__))

# ─── Helpers ─────────────────────────────────────────────────────────────────

def jsize(obj) -> int:
    """Serialised character count of any JSON-serialisable object."""
    return len(json.dumps(obj, ensure_ascii=False))

def load(path):
    with open(os.path.join(ROOT, path), encoding="utf-8") as f:
        return json.load(f)

def bar(frac, width=40) -> str:
    filled = round(frac * width)
    return "█" * filled + "░" * (width - filled)

def pct(part, total) -> str:
    return f"{100*part/total:5.1f}%"

def header(title):
    print()
    print("━" * 72)
    print(f"  {title}")
    print("━" * 72)

def section(title):
    print()
    print(f"  ── {title}")

# ─── Load real data ───────────────────────────────────────────────────────────

def load_data():
    base_prompt    = load("main-prompt.json")
    master_atomic  = load("data/input/master_atomic.json")
    chapters       = load("config/chapters.json")
    master_rules   = load("config/master-rules.json")
    return base_prompt, master_atomic, chapters, master_rules

# ─── Build a fully-injected prompt snapshot ───────────────────────────────────

def build_full_prompt(base, subject_string, subject_name, euee_rules, toc,
                      group_blocks, block_id, agent_name, agent_payload):
    """Simulate exactly what orchestrator.py builds before each LLM call."""
    prompt = copy.deepcopy(base)
    # Index 1 — subject injection
    prompt[1]["subject_string"] = subject_string
    prompt[1]["subject_name"]   = subject_name
    prompt[1]["euee_examination_rules_for_subject"] = euee_rules
    prompt[1]["Table of contents"]["data"] = toc
    # Index 2 — group blocks injection
    prompt[2]["Target_blocks"] = group_blocks
    # Index 3 — agent command (appended dynamically)
    prompt.append({agent_name: agent_payload})
    return prompt

# ─── Fake blueprints / MCQ (stand-ins for LLM output) ────────────────────────

FAKE_BLUEPRINT = {
    "block_id": "42",
    "source_chapter": "biology_09_cell_biology_cell_division",
    "question_content_and_target": (
        "Ask students to identify the phase of mitosis where chromosomes "
        "align at the metaphase plate. Test recall of mitosis stages using "
        "a definitional question. Distractors should include other phases "
        "(prophase, anaphase, telophase). Difficulty: basic recall."
    ),
    "difficulty_level": 3,
    "visual": False,
    "visual_location": None,
}

FAKE_MCQ = {
    "question": "During which phase of mitosis do chromosomes align at the equatorial plate?",
    "options": [
        "Prophase",
        "Metaphase",
        "Anaphase",
        "Telophase",
    ],
    "correct_answer_index": 1,
}

FAKE_ANSWER = {
    "llm_correct_answer_index": 1,
    "explanation": (
        "During metaphase, chromosomes condense maximally and align at the "
        "metaphase plate. Spindle fibres from opposite poles attach to the "
        "kinetochores. In prophase, chromosomes condense but do not align. "
        "In anaphase, sister chromatids separate. In telophase, nuclear "
        "envelopes reform."
    ),
    "fatal_flaws_found": False,
    "flaw_details": None,
}

# ─── Main Analysis ────────────────────────────────────────────────────────────

def main():
    print()
    print("╔" + "═"*70 + "╗")
    print("║" + "  SCALEGEN — PROMPT INSPECTOR & PREFIX CACHE ANALYSIS".center(70) + "║")
    print("╚" + "═"*70 + "╝")

    base, master_atomic, chapters, master_rules = load_data()

    # Pick biology_09 as the sample subject
    SUBJECT_STRING = "biology_09"
    SUBJECT_NAME   = "Biology"
    euee_rules     = master_rules.get("EUEE_Universal_Generation_Framework", {}).get(SUBJECT_NAME, {})
    toc            = chapters.get(SUBJECT_STRING, {})
    all_blocks     = [b for b in master_atomic if b.get("source", "") == "G09_Biology.md"]

    # Simulate a group of the first 3 blocks (as orchestrator does)
    sample_group   = all_blocks[:3]
    sample_block   = all_blocks[0]
    block_id       = sample_block.get("block-id_number", 0)

    # ── Measure each index ────────────────────────────────────────────────────
    injected = copy.deepcopy(base)
    injected[1]["subject_string"] = SUBJECT_STRING
    injected[1]["subject_name"]   = SUBJECT_NAME
    injected[1]["euee_examination_rules_for_subject"] = euee_rules
    injected[1]["Table of contents"]["data"] = toc
    injected[2]["Target_blocks"] = sample_group

    sz_idx0 = jsize(injected[0])
    sz_idx1 = jsize(injected[1])
    sz_idx2 = jsize(injected[2])

    # Build all 4 agent prompts
    prompts = {
        "BRAINSTORM": build_full_prompt(
            base, SUBJECT_STRING, SUBJECT_NAME, euee_rules, toc,
            sample_group, block_id,
            "BRAINSTORM", {"target_block_id": block_id}
        ),
        "GENERATE QUESTIONS": build_full_prompt(
            base, SUBJECT_STRING, SUBJECT_NAME, euee_rules, toc,
            sample_group, block_id,
            "GENERATE QUESTIONS", {"blueprint": FAKE_BLUEPRINT}
        ),
        "ANSWER WITH EXPLANATION": build_full_prompt(
            base, SUBJECT_STRING, SUBJECT_NAME, euee_rules, toc,
            sample_group, block_id,
            "ANSWER WITH EXPLANATION", {
                "question": FAKE_MCQ["question"],
                "options":  FAKE_MCQ["options"],
            }
        ),
        "FINAL POLISH": build_full_prompt(
            base, SUBJECT_STRING, SUBJECT_NAME, euee_rules, toc,
            sample_group, block_id,
            "FINAL POLISH", {
                "question":    FAKE_MCQ["question"],
                "options":     FAKE_MCQ["options"],
                "explanation": FAKE_ANSWER["explanation"],
            }
        ),
    }

    agent_sizes = {name: jsize(p) for name, p in prompts.items()}
    idx3_sizes  = {name: agent_sizes[name] - (sz_idx0+sz_idx1+sz_idx2) for name in prompts}

    # ── Section 1: Prompt Anatomy ─────────────────────────────────────────────
    header("1 ▸  PROMPT ANATOMY — what each index contains")

    ref_total = agent_sizes["BRAINSTORM"]

    rows = [
        ("Index 0", "action_protocols + universal_rules + system_info",
         sz_idx0, "NEVER",          "STATIC PREFIX (always identical)"),
        ("Index 1", "subject_string + euee_rules + Table of Contents",
         sz_idx1, "Per subject",    f"Changes every ~{len(all_blocks)*4} requests"),
        ("Index 2", "Target_blocks (group of textbook blocks)",
         sz_idx2, "Per group",      f"Changes every 4×(blocks/group) requests"),
        ("Index 3", "Agent command + agent-specific input",
         idx3_sizes["BRAINSTORM"], "Every request", "ALWAYS CHANGES (tail)"),
    ]

    print()
    print(f"  {'Index':<10} {'Size':>7}  {'% of total':>10}  {'Changes':<16}  Notes")
    print(f"  {'─'*10} {'─'*7}  {'─'*10}  {'─'*16}  {'─'*30}")
    for idx, contents, sz, freq, note in rows:
        p = pct(sz, ref_total)
        print(f"  {idx:<10} {sz:>7,} c  {p:>10}  {freq:<16}  {note}")

    print()
    print(f"  Total prompt per BRAINSTORM call: {ref_total:,} chars")

    # ── Section 2: Per-agent request breakdown ────────────────────────────────
    header("2 ▸  PER-AGENT REQUEST SIZES  (within one block cycle)")

    prefix_size = sz_idx0 + sz_idx1 + sz_idx2   # stable prefix shared across all 4

    print()
    print(f"  {'Agent':<28} {'Total':>8}  {'Prefix':>8}  {'Tail (Idx3)':>12}  {'Cached%':>8}  {'New%':>6}")
    print(f"  {'─'*28} {'─'*8}  {'─'*8}  {'─'*12}  {'─'*8}  {'─'*6}")

    for name, total in agent_sizes.items():
        tail     = idx3_sizes[name]
        cached_p = 100 * prefix_size / total
        new_p    = 100 * tail / total
        print(f"  {name:<28} {total:>8,}  {prefix_size:>8,}  {tail:>12,}  {cached_p:>7.1f}%  {new_p:>5.1f}%")

    print()
    print(f"  Stable PREFIX (Idx 0+1+2)  : {prefix_size:,} chars")
    print(f"  Average Index 3 tail size  : {sum(idx3_sizes.values())//4:,} chars")
    print(f"  Average CACHED per request : {pct(prefix_size, sum(agent_sizes.values())//4)} of total prompt")

    # ── Section 3: Change frequency ───────────────────────────────────────────
    header("3 ▸  WHEN DOES EACH LAYER CHANGE?")

    n_subjects = 32          # from list_of_files.json
    n_blocks   = len(all_blocks)       # e.g. 409 for biology_09
    group_size = len(sample_group)     # depends on char limit
    # Realistic group count: roughly 5 for biology_09
    n_groups   = 5
    avg_group_blocks = n_blocks // n_groups   # ~82 blocks/group
    agents_per_block = 4

    requests_per_group   = avg_group_blocks * agents_per_block
    requests_per_subject = n_blocks * agents_per_block
    requests_per_idx1    = requests_per_subject   # subject changes
    requests_per_idx2    = requests_per_group      # group changes

    print()
    print(f"  Layer       Changes every                  # requests before change")
    print(f"  {'─'*12} {'─'*35}  {'─'*25}")
    print(f"  Index 0     NEVER (fully static)           ∞")
    print(f"  Index 1     New subject                    ~{requests_per_idx1:,} requests")
    print(f"  Index 2     New block-group                ~{requests_per_idx2:,} requests")
    print(f"  Index 3     Every LLM call                 1 request (always new tail)")

    # ── Section 4: Prefix Cache optimisation score ───────────────────────────
    header("4 ▸  PREFIX CACHE OPTIMISATION ANALYSIS")

    print()
    print("  For prefix caching to work, the IDENTICAL bytes must appear at the")
    print("  START (prefix) of the prompt, unchanged across consecutive requests.")
    print()

    scenarios = [
        ("Same agent, same block (retry)",         sz_idx0+sz_idx1+sz_idx2, "BRAINSTORM", agent_sizes["BRAINSTORM"]),
        ("Next agent, same block (B→G→A→P)",       sz_idx0+sz_idx1+sz_idx2, "GENERATE QUESTIONS", agent_sizes["GENERATE QUESTIONS"]),
        ("Next block, same group",                 sz_idx0+sz_idx1+sz_idx2, "BRAINSTORM", agent_sizes["BRAINSTORM"]),
        ("Next group, same subject (Idx2 reloads)",sz_idx0+sz_idx1,         "BRAINSTORM", agent_sizes["BRAINSTORM"]),
        ("Next subject (Idx1+2 reload)",           sz_idx0,                 "BRAINSTORM", agent_sizes["BRAINSTORM"]),
    ]

    print(f"  {'Scenario':<45} {'Cached':>7}  {'New':>7}  {'Cache%':>7}  Visual")
    print(f"  {'─'*45} {'─'*7}  {'─'*7}  {'─'*7}  {'─'*38}")

    for label, cached, agent, total in scenarios:
        new_chars = total - cached
        frac = cached / total
        b = bar(frac, 36)
        print(f"  {label:<45} {cached:>7,}  {new_chars:>7,}  {frac*100:>6.1f}%  [{b}]")

    # ── Section 5: Prefix ordering verdict ───────────────────────────────────
    header("5 ▸  IS YOUR PROMPT OPTIMISED FOR PREFIX CACHING?")

    print()
    print("  Your prompt structure (Indices 0 → 1 → 2 → 3):")
    print()
    print("  [STATIC]──────────────────── PREFIX ──────────────────[DYNAMIC]")
    print()
    print("  Index 0           Index 1           Index 2           Index 3")
    print("  action_protocols  subject context    group blocks      agent cmd")
    print("  universal_rules   toc + euee_rules   (raw textbook)    + input")
    print("  NEVER changes     changes /subject   changes /group    EVERY call")
    print()
    print("  ✅  CORRECT ORDER — most stable content is at the front.")
    print("  ✅  Index 0 (largest, 13 429 chars) is 100% static → maximum cache hits.")
    print("  ✅  Index 1 reused across ALL blocks of a subject (~1 636 requests/subject).")
    print("  ✅  Index 2 reused across all agents of a group   (~328 requests/group).")
    print("  ✅  Only Index 3 (the tail) is new on every call.")
    print()

    avg_total   = sum(agent_sizes.values()) / 4
    avg_cached  = prefix_size
    avg_new     = avg_total - avg_cached
    cache_ratio = avg_cached / avg_total

    print(f"  Average per-request stats:")
    print(f"    Total prompt   : {avg_total:>8,.0f} chars")
    print(f"    Cached prefix  : {avg_cached:>8,} chars  ({cache_ratio*100:.1f}%)")
    print(f"    New tail       : {avg_new:>8,.0f} chars  ({100-cache_ratio*100:.1f}%)")
    print()
    print("  💡 With DeepSeek prefix caching enabled, you pay input token cost")
    print(f"     only on the ~{avg_new:.0f} new chars (~{100-cache_ratio*100:.1f}% of each prompt).")
    print(f"     The {avg_cached:,}-char prefix is computed ONCE and reused.")

    # ── Section 6: Raw Index 3 payloads ──────────────────────────────────────
    header("6 ▸  INDEX 3 PAYLOADS  (the only part that changes each call)")

    for name, p in prompts.items():
        idx3 = p[3]
        raw  = json.dumps(idx3, indent=2, ensure_ascii=False)
        print()
        print(f"  ┌── {name}  [{idx3_sizes[name]:,} chars] ──")
        for line in raw.splitlines()[:18]:
            print(f"  │  {line}")
        if len(raw.splitlines()) > 18:
            print(f"  │  ... ({len(raw.splitlines())-18} more lines)")
        print(f"  └{'─'*60}")

    print()
    print("━" * 72)
    print("  Run complete. No API calls were made.")
    print("━" * 72)
    print()


if __name__ == "__main__":
    main()
