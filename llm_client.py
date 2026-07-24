"""
llm_client.py
─────────────
Shared DeepSeek LLM client used by every agent in the pipeline.

PROVIDER
────────
We call the official DeepSeek API directly (https://api.deepseek.com).
No third-party gateways or proxies are involved.

CONTEXT CACHING (prefix caching)
─────────────────────────────────
DeepSeek natively supports prefix (KV) caching on its API.
For cache hits to occur, the leading tokens of the prompt must be
BYTE-FOR-BYTE identical across requests.  We ensure this by:

  1. Serialising the prompt with compact separators (no spaces/indentation)
     so whitespace differences can never break the prefix.
  2. Placing stable content (system-info, rules, TOC + blocks — dicts 0-2)
     at the TOP and the dynamic command dict (dict 3) at the BOTTOM.
     Only the last few hundred tokens ever change; the first ~24 k tokens
     are always an exact cache hit.

DeepSeek reports cache stats natively in the usage object:
    prompt_cache_hit_tokens  — tokens served from KV cache (discounted)
    prompt_cache_miss_tokens — tokens computed fresh (full price)
Both are logged after every call.
"""

import json
import os
import re
import logging
import time

from openai import OpenAI
from dotenv import load_dotenv

# ── Load .env from the project root ──────────────────────────────────────────
_ENV_PATH = os.path.join(os.path.dirname(__file__), ".env")
load_dotenv(_ENV_PATH, override=True)

DEEPSEEK_API_KEY  = os.getenv("DEEPSEEK_API_KEY")
DEEPSEEK_BASE_URL = "https://api.deepseek.com"      # native DeepSeek API
DEEPSEEK_MODEL    = "deepseek-chat"                 # DeepSeek V3 (latest)

logger = logging.getLogger("pipeline")


# ─── Client ──────────────────────────────────────────────────────────────────

def _get_client() -> OpenAI:
    """
    Build the OpenAI-compatible client pointed at the native DeepSeek API.
    """
    if not DEEPSEEK_API_KEY:
        raise EnvironmentError(
            "DEEPSEEK_API_KEY is missing. "
            "Add it to the .env file as DEEPSEEK_API_KEY=<your-deepseek-api-key>"
        )
    return OpenAI(
        api_key=DEEPSEEK_API_KEY,
        base_url=DEEPSEEK_BASE_URL,
    )


# ─── Response Cleaning ───────────────────────────────────────────────────────

def _strip_fences(text: str) -> str:
    """Remove ```json ... ``` or ``` ... ``` markdown fences if present."""
    text = text.strip()
    match = re.match(r"^```(?:json)?\s*([\s\S]*?)```\s*$", text, re.DOTALL)
    if match:
        return match.group(1).strip()
    return text


# ─── Cache Stats Logger ───────────────────────────────────────────────────────

def _log_cache_stats(agent_name: str, usage) -> None:
    """
    Log prefix cache hit/miss stats from the response usage object.

    DeepSeek returns cache data inside usage:
        prompt_cache_hit_tokens  — tokens read from KV cache (discounted)
        prompt_cache_miss_tokens — tokens computed fresh
    """
    if usage is None:
        return

    total_prompt = getattr(usage, "prompt_tokens", None)
    completion   = getattr(usage, "completion_tokens", None)
    cost         = getattr(usage, "cost", None)

    # DeepSeek official API: top-level fields
    hit  = getattr(usage, "prompt_cache_hit_tokens",  None)
    miss = getattr(usage, "prompt_cache_miss_tokens", None)

    # Fallback/Write logic (if applicable)
    write = 0

    if hit is None:
        logger.info(
            f"[{agent_name}] ⚠  cache stats not in usage — "
            f"prompt_tokens={total_prompt}, cost=${cost:.6f}" if cost else
            f"[{agent_name}] ⚠  cache stats not in usage — prompt_tokens={total_prompt}"
        )
        return

    hit  = hit  or 0
    miss = miss if miss is not None else ((total_prompt or 0) - hit)
    miss = miss or 0
    total_input = hit + miss
    cache_pct = (hit / total_input * 100) if total_input > 0 else 0.0

    if cache_pct >= 90:
        grade = "🟢 EXCELLENT"
    elif cache_pct >= 70:
        grade = "🟡 GOOD"
    elif cache_pct >= 40:
        grade = "🟠 PARTIAL"
    elif hit == 0 and write > 0:
        grade = "❄️  COLD — cache written, warm next request"
    else:
        grade = "🔴 COLD (first request)"

    cost_str = f" | COST: ${cost:.6f}" if cost is not None else ""
    write_str = f" | WRITE: {write:,} tk" if write > 0 else ""
    logger.info(
        f"[{agent_name}] 📦 PREFIX CACHE — "
        f"HIT: {hit:,} tk | MISS: {miss:,} tk{write_str} | "
        f"RATIO: {cache_pct:.1f}% | {grade}{cost_str}"
    )

    logger.debug(
        f"[{agent_name}] token breakdown — "
        f"prompt={total_prompt:,} | completion={completion or 0:,} | "
        f"total={((total_prompt or 0) + (completion or 0)):,}"
    )


# ─── Main API Call ────────────────────────────────────────────────────────────

def call_llm(prompt: list, agent_name: str, session_id: str = None, max_retries: int = 2) -> object:
    """
    Send the prompt to DeepSeek V3 via the official DeepSeek API.

    Args:
        prompt      : The full 4-dict prompt list.  Dicts 0-2 are stable
                      (system info, rules, TOC+blocks); dict 3 is the
                      dynamic agent command.  Stable content MUST come first
                      so the KV-cache prefix covers the bulk of the tokens.
        agent_name  : Human-readable label for logging.
        session_id  : Optional label for log correlation (unused by API).
        max_retries : Extra attempts after the first failure (default 2 → 3 tries).

    Returns:
        Parsed Python object (list or dict).

    Raises:
        ValueError       : LLM response is not valid JSON after all retries.
        EnvironmentError : DEEPSEEK_API_KEY missing.
    """
    client = _get_client()

    # ── Serialise prompt — COMPACT, no indentation ────────────────────────────
    # Using separators=(',', ':') removes ALL spaces from the JSON string.
    # This is critical: even a single extra space would shift every byte in
    # the dynamic suffix and break the prefix cache.
    user_message = json.dumps(prompt, ensure_ascii=False, separators=(',', ':'))

    logger.info(
        f"[{agent_name}] → Sending to DeepSeek API ({DEEPSEEK_MODEL}) | "
        f"prompt size: {len(user_message):,} chars"
    )

    # Log exact prompt for debugging
    from datetime import datetime
    req_log_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "requests_log.txt")
    try:
        with open(req_log_path, "a", encoding="utf-8") as f:
            f.write("=" * 80 + "\n")
            f.write(
                f"AGENT: {agent_name} | "
                f"TIMESTAMP: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | "
                f"PROMPT SIZE: {len(user_message):,} chars | "
                f"SESSION: {session_id}\n"
            )
            f.write("=" * 80 + "\n")
            f.write(user_message + "\n\n")
    except Exception as e:
        logger.error(f"[{agent_name}] Failed to write to requests_log.txt: {e}")

    last_error = None
    attempts = max(1, max_retries + 1)

    for attempt in range(1, attempts + 1):
        try:
            response = client.chat.completions.create(
                model=DEEPSEEK_MODEL,
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "You are a strict JSON-only output machine. "
                            "You MUST respond with valid JSON and nothing else. "
                            "No markdown, no prose, no code fences."
                        ),
                    },
                    {
                        "role": "user",
                        "content": user_message,
                    },
                ],
                temperature=0.3,
                max_tokens=8192,
            )

            _log_cache_stats(agent_name, response.usage)

            raw = response.choices[0].message.content
            cleaned = _strip_fences(raw)
            logger.debug(f"[{agent_name}] ← Raw response: {len(raw):,} chars")

            parsed = json.loads(cleaned)
            logger.info(f"[{agent_name}] ✓ JSON parsed successfully.")
            return parsed

        except json.JSONDecodeError as e:
            last_error = ValueError(
                f"[{agent_name}] Could not parse LLM response as JSON: {e}"
            )
            logger.error(f"[{agent_name}] ✗ JSON parse failed (attempt {attempt}/{attempts}): {e}")
        except Exception as e:
            last_error = e
            logger.error(f"[{agent_name}] ✗ API/call failed (attempt {attempt}/{attempts}): {e}")

        if attempt < attempts:
            backoff = 1.5 * attempt
            logger.info(f"[{agent_name}] Retrying in {backoff:.1f}s...")
            time.sleep(backoff)

    raise last_error
