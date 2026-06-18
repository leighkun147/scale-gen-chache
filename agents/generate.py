import copy

action_instruction_generate = {
    "GENERATE QUESTIONS": {
        "input": "{BRAINSTORM}"
    }
}

def run_generate(base_prompt, previous_output):
    """
    Accepts the base 3-element prompt and previous_output.
    Appends the GENERATE QUESTIONS instruction dictionary and returns the output.
    """
    prompt = copy.deepcopy(base_prompt)
    instruction = copy.deepcopy(action_instruction_generate)
    instruction["GENERATE QUESTIONS"]["input"] = previous_output
    prompt.append(instruction)
    
    # TODO: Send `prompt` to the Generate LLM API
    output = f"{{placeholder output from GENERATE QUESTIONS}}"
    return output