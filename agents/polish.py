"""
agents/polish.py — Stage 4: FINAL POLISH
"""
import copy
import logging
from llm_client import call_llm

logger = logging.getLogger("pipeline")


def run_polish(base_prompt, polish_payload, session_id=None):
    """
    Stage 4 — FINAL POLISH

    Receives ONLY question, options, explanation.
    Protected metadata (correct_answer_index, block_id, difficulty_level,
    source_chapter) is NEVER sent here — the orchestrator stitches it back
    after this call.

    CRITICAL: The LLM must NOT reorder options — the index is positionally locked.

    Returns : dict with:
      - polished_question     (str)
      - polished_options      (list[str], same order as input)
      - polished_explanation  (str)
    """
    prompt = copy.deepcopy(base_prompt)
    prompt.append({
        "FINAL POLISH": {
            "question":    polish_payload["question"],
            "options":     polish_payload["options"],
            "explanation": polish_payload["explanation"]
        }
    })

    logger.info("[POLISH] Calling LLM (question + options + explanation only)")
    result = call_llm(prompt, agent_name="FINAL POLISH", session_id=session_id)

    if isinstance(result, dict):
        logger.info("[POLISH] Polished output received.")
        return result
    elif isinstance(result, list) and len(result) > 0 and isinstance(result[0], dict):
        logger.info("[POLISH] Polished output extracted from list.")
        return result[0]

    logger.warning(f"[POLISH] Expected dict, got {type(result).__name__}. Returning {{}}.")
    return {}