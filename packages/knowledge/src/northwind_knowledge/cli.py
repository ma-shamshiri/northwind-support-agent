"""Knowledge base command line.

    uv run northwind-knowledge validate [--knowledge-base knowledge_base]

`validate` checks every document's front matter and structure, then its consistency
with the backoffice and the agent policy (facts.py). It prints every problem and
exits 1 if there are any. It opens no connection and calls no API.

Paths are relative to the current directory; run commands from the repository root.
"""

import argparse
import sys
from pathlib import Path

from northwind_knowledge.documents import KnowledgeBaseError, load_documents
from northwind_knowledge.facts import check_documents

DEFAULT_KNOWLEDGE_BASE = Path("knowledge_base")


def _validate(directory: Path) -> int:
    try:
        documents = load_documents(directory)
    except KnowledgeBaseError as exc:
        problems = exc.problems
    else:
        # Imported here: it pulls in the backoffice, which only this command needs.
        from northwind_knowledge.system_facts import load_system_facts

        problems = check_documents(documents, load_system_facts())
    if problems:
        sys.stderr.write("".join(f"{problem}\n" for problem in problems))
        sys.stderr.write(f"{len(problems)} problem(s).\n")
        return 1
    sys.stdout.write(f"{len(documents)} documents valid and consistent with the backoffice.\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="northwind-knowledge", description="Knowledge base commands."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    validate = commands.add_parser(
        "validate", help="check documents and their consistency with the backoffice"
    )
    validate.add_argument("--knowledge-base", type=Path, default=DEFAULT_KNOWLEDGE_BASE)
    args = parser.parse_args(argv)

    if args.command == "validate":
        return _validate(args.knowledge_base)
    raise AssertionError(f"unhandled command {args.command}")


if __name__ == "__main__":
    sys.exit(main())
