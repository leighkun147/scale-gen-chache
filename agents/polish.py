import copy

action_instruction_polish = {
    "FINAL POLISH": {
        "input": "{ANSWER WITH EXPLANATION}"
    }
}

def run_polish(base_prompt, previous_output):
    """
    Accepts the base 3-element prompt and previous_output.
    Appends the FINAL POLISH instruction dictionary and returns the output.
    """
    prompt = copy.deepcopy(base_prompt)
    instruction = copy.deepcopy(action_instruction_polish)
    instruction["FINAL POLISH"]["input"] = previous_output
    prompt.append(instruction)
    
    # TODO: Send `prompt` to the Polish LLM API
    output = f"{{placeholder output from FINAL POLISH}}"
    return output