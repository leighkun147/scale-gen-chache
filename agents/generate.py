"""
agents/generate.py — Stage 2: GENERATE QUESTIONS
"""
import copy
import logging
from llm_client import call_llm

logger = logging.getLogger("pipeline")


def run_generate(base_prompt, blueprint, session_id=None):
    """
    Stage 2 — GENERATE QUESTIONS

    Sends one non-visual blueprint to DeepSeek to produce a full MCQ.

    Returns : dict with:
      - question              (str)
      - options               (list[str], len=4)
      - correct_answer_index  (int, 0–3)   ← captured & protected by orchestrator
    """
    prompt = copy.deepcopy(base_prompt)
    prompt.append({
        "GENERATE QUESTIONS": {
            "blueprint": blueprint
        }
    })

    logger.info(f"[GENERATE] Calling LLM for blueprint block_id={blueprint.get('block_id')}")
    result = call_llm(prompt, agent_name="GENERATE QUESTIONS", session_id=session_id)

    if isinstance(result, dict):
        logger.info(f"[GENERATE] MCQ received. correct_answer_index={result.get('correct_answer_index')}")
        return result
    elif isinstance(result, list) and len(result) > 0 and isinstance(result[0], dict):
        logger.info(f"[GENERATE] MCQ received from list. correct_answer_index={result[0].get('correct_answer_index')}")
        return result[0]

    logger.warning(f"[GENERATE] Expected dict, got {type(result).__name__}. Returning {{}}.")
    return {}