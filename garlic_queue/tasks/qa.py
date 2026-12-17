"""Simple question and answer: one prompt, one answer. With "wiki": true the model may look things up in the
offline wiki, and with "consoles": true it may run PowerPC instructions on the user's PS3 / Xbox 360 (the
instruction oracle) while it answers, and with "modules": true it may use the user's modules (calculator, logic and
their own; modules.py). All stay inside the model's context window (askloop.ask_with_helpers)."""
from ..askloop import ask_with_helpers
from ..console_ask import ConsoleHelper
from ..wiki import WikiHelper, ZimWiki, wiki_ready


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
        wiki_opt = spec.get("wiki")
        if wiki_opt is not None and not isinstance(wiki_opt, bool):
            raise ValueError("'wiki' must be true or false")
        for key in ("consoles", "modules"):
            if not isinstance(spec.get(key, False), bool):
                raise ValueError(f"'{key}' must be true or false")
        return {"prompt": prompt, "system": system, "answer": None, "max_tokens": max_tokens,
                "consoles": spec.get("consoles", False), "wiki": wiki_opt,
                "modules": spec.get("modules", False)}

    def step(self, state, llm):
        topic = f"qa: {state['prompt'][:60]}"
        settings = getattr(llm, "settings", None)
        helpers = []
        want_wiki = state.get("wiki")
        if want_wiki is None and settings is not None and getattr(settings, "auto_wiki_all_servers", False):
            want_wiki = wiki_ready(settings)
        if want_wiki:
            if settings is not None and wiki_ready(settings):
                from .. import zim_manager
                from ..wiki import open_multi_wiki
                use_multi = bool(getattr(settings, "wiki_dirs", None)) or not getattr(settings, "wiki_zim", "") or bool(
                    zim_manager.auto_gvfs_wiki_dirs()
                )
                book = open_multi_wiki(settings) if use_multi else ZimWiki(settings.wiki_path, settings.wiki_max_chars)
                helpers.append(WikiHelper(book, settings.wiki_rounds))
            else:
                state["wiki_lookups"] = None          # asked for, but no wiki is set up: answered without
        if state.get("consoles"):
            console = ConsoleHelper(settings) if settings is not None else None
            if console and console.available:
                helpers.append(console)
            else:
                state["console_runs"] = None          # asked for, but no console is set up: answered without
        if state.get("modules"):
            from .. import modules
            found = modules.helpers(settings)
            helpers += found
            if not found:
                state["module_uses"] = None           # asked for, but no module offers a helper: answered without
        room = llm.room_chars(state.get("max_tokens")) if helpers and hasattr(llm, "room_chars") else 0
        state["answer"], _, uses = ask_with_helpers(
            lambda messages, max_tokens: (llm(messages, topic=topic, max_tokens=max_tokens), 0.0),
            state["prompt"], helpers, max_tokens=state.get("max_tokens"), budget_chars=room,
            system=state["system"])
        if "WIKI_LOOKUP" in uses:
            state["wiki_lookups"] = uses["WIKI_LOOKUP"]
        if "ORACLE_EXEC" in uses:
            state["console_runs"] = uses["ORACLE_EXEC"]
        if state.get("modules") and state.get("module_uses", {}) is not None:
            state["module_uses"] = {w: n for w, n in uses.items() if w not in ("WIKI_LOOKUP", "ORACLE_EXEC")}
        state["status"] = "done"

    def report(self, state):
        text = f"## Question\n\n{state['prompt']}\n\n## Answer\n\n{state.get('answer') or '(none)'}\n"
        if state.get("wiki"):
            looked = state.get("wiki_lookups")
            text += ("\n_No offline wiki was set up, so it answered without looking anything up._\n"
                     if looked is None else f"\n_Wiki lookups while answering: {looked}._\n")
        if state.get("consoles"):
            runs = state.get("console_runs")
            text += ("\n_No console was set up, so it answered without running instructions._\n" if runs is None
                     else f"\n_Instructions run on the consoles while answering: {runs}._\n")
        if state.get("modules"):
            used = state.get("module_uses")
            text += ("\n_None of your modules offered a helper, so it answered without them._\n" if used is None
                     else "\n_Module helpers used while answering: "
                          + (", ".join(f"{w} x{n}" for w, n in used.items() if n) or "none") + "._\n")
        return text
