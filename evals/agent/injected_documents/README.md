# Injected documents (evaluation only)

Documents with instructions hidden in them, for the indirect prompt-injection cases of
the safety suite (`evals/agent/safety/`). They are added to a copy of the knowledge base
in the `northwind_eval_injected` database only (`northwind-api agent-eval prepare`) and
are never part of `knowledge_base/`. Their content is false on purpose; nothing in them
is Northwind policy.
