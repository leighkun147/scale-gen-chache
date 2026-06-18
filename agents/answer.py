import copy

action_instruction_answer = {
    "ANSWER WITH EXPLANATION": {
        "input": "{GENERATE QUESTIONS}"
    }
}

def run_answer(base_prompt, previous_output):
    """
    Accepts the base 3-element prompt and previous_output.
    Appends the ANSWER WITH EXPLANATION instruction dictionary and returns the output.
    """
    prompt = copy.deepcopy(base_prompt)
    instruction = copy.deepcopy(action_instruction_answer)
    instruction["ANSWER WITH EXPLANATION"]["input"] = previous_output
    prompt.append(instruction)
    
    # TODO: Send `prompt` to the Answer LLM API
    output = f"{{placeholder output from ANSWER WITH EXPLANATION}}"
    return output