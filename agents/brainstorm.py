import copy

action_instruction_brainstorm = {
    "BRAINSTORM": {
        "target-block": "here we will have a target it it will be set by the orchestrator.py"
    }
}

def run_brainstorm(base_prompt, block_id):
    """
    Accepts the base 3-element prompt and block_id.
    Appends the BRAINSTORM instruction dictionary and returns the output.
    """
    prompt = copy.deepcopy(base_prompt)
    instruction = copy.deepcopy(action_instruction_brainstorm)
    instruction["BRAINSTORM"]["target-block"] = block_id
    prompt.append(instruction)
    
    # TODO: Send `prompt` to the Brainstorm LLM API
    output = f"{{placeholder output from BRAINSTORM for block {block_id}}}"
    return output