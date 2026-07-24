"""
agents/answer.py — Stage 3: ANSWER WITH EXPLANATION (Blind Auditor)
"""
import copy
import logging
from llm_client import call_llm

logger = logging.getLogger("pipeline")


def run_answer(base_prompt, blind_payload, session_id=None):
    """
    Stage 3 — ANSWER WITH EXPLANATION (Blind Auditor)

    Receives ONLY question + options (correct_answer_index is stripped by
    the orchestrator before this call). The LLM independently solves the
    question and flags any fatal flaws.

    Returns : dict with:
      - llm_correct_answer_index  (int, 0–3)
      - explanation               (str)
      - fatal_flaws_found         (bool)
      - flaw_details              (str | null)
    """
    prompt = copy.deepcopy(base_prompt)
    prompt.append({
        "ANSWER WITH EXPLANATION": {
            "question": blind_payload["question"],
            "options":  blind_payload["options"]
        }
    })

    logger.info("[ANSWER] Calling LLM (blind auditor — no correct_answer_index sent)")
    result = call_llm(prompt, agent_name="ANSWER WITH EXPLANATION", session_id=session_id)

    if isinstance(result, dict):
        logger.info(f"[ANSWER] llm_correct_answer_index={result.get('llm_correct_answer_index')} | fatal_flaws={result.get('fatal_flaws_found')}")
        return result
    elif isinstance(result, list) and len(result) > 0 and isinstance(result[0], dict):
        logger.info(f"[ANSWER] Extracted from list. llm_correct_answer_index={result[0].get('llm_correct_answer_index')} | fatal_flaws={result[0].get('fatal_flaws_found')}")
        return result[0]

    logger.warning(f"[ANSWER] Expected dict, got {type(result).__name__}. Returning {{}}.")
    return {}