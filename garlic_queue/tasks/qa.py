"""Simple question and answer: one prompt, one answer."""


class QATask:
    kind = "qa"

    def start(self, spec):
        prompt = spec.get("prompt") or ""
        system = spec.get("system", "")
        if not isinstance(prompt, str) or not isinstance(system, str):
            raise ValueError("'prompt' and 'system' must be text")
        prompt = prompt.strip()
        if not prompt:
            raise ValueError("a qa job needs a non-empty 'prompt'")
        max_tokens = spec.get("max_tokens")
        if max_tokens is not None and (isinstance(max_tokens, bool) or not isinstance(max_tokens, int)
                                       or not 16 <= max_tokens <= 32768):
            raise ValueError("max_tokens must be a whole number from 16 to 32768")
        return {"prompt": prompt, "system": system, "answer": None, "max_tokens": max_tokens}

    def step(self, state, llm):
        messages = []
        if state["system"]:
            messages.append({"role": "system", "content": state["system"]})
        messages.append({"role": "user", "content": state["prompt"]})
        state["answer"] = llm(messages, topic=f"qa: {state['prompt'][:60]}", max_tokens=state.get("max_tokens"))
        state["status"] = "done"

    def report(self, state):
        return f"## Question\n\n{state['prompt']}\n\n## Answer\n\n{state.get('answer') or '(none)'}\n"
