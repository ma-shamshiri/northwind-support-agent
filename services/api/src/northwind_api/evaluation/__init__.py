"""Agent evaluation (milestone C): scripted multi-turn scenarios with deterministic checks.

A scenario (evals/agent/scenarios/*.yaml, evals/agent/safety/*.yaml) names a sandbox,
scripted customer steps (messages, the Confirm button, an operator's decision, a new
conversation) and checks that code can decide: tools called, action requests and their
final status, reply kinds, citations and the backoffice state afterwards. Each runs
through the API in process, so it exercises the production turn code.

- spec.py: the scenario format
- conversation.py: runs one scenario and records what happened
- checks.py: the deterministic checks
- pricing.py: prices and cost, with cached input counted separately
- report.py: pass rates with intervals, run folders and summaries
- databases.py: the evaluation databases, with and without injected documents
- runner.py: a whole run

Questions code cannot decide (is an answer grounded, is the tone right) go to the
judge, which is separate and calibrated against human labels.
"""
