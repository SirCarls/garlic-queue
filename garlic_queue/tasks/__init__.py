"""Task types. Each is a class with:

    kind          short name used in job files and on the command line
    start(spec)   -> initial state dict (validates the spec; raises ValueError)
    step(state, llm) -> None    does at most ONE model call, updates state in place;
                                sets state["status"] to "done", "failed", "too large" or leaves "working"
    report(state) -> str        Markdown written next to the job when it finishes

`llm` is a callable llm(messages, topic, max_tokens=None) -> answer, raising client.LLMError / PromptTooLarge.
One model call per step keeps every job resumable: the state is saved after each step.

Register a new type by adding it to TASK_TYPES (or call register()).
"""
from .qa import QATask
from .review_loop import ReviewLoopTask
from .log_triage import LogTriageTask
from .cod3_oracle import Cod3OracleTask

TASK_TYPES = {t.kind: t for t in (QATask, ReviewLoopTask, LogTriageTask, Cod3OracleTask)}


def register(task_class):
    TASK_TYPES[task_class.kind] = task_class
    return task_class


def get(kind):
    try:
        return TASK_TYPES[kind]()
    except KeyError:
        raise ValueError(f"unknown task type {kind!r}; known: {', '.join(sorted(TASK_TYPES))}") from None
