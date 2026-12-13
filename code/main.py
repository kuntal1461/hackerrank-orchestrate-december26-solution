"""Entry point: ``python3 code/main.py`` (README.md › Quick Start).

Modes:
* default (AI agent, M03-T04): local Ollama models (``--config code/config/ollama.toml``), phases creative ->
  decide -> evaluate -> revise. Work files go to ``code/.work/agent/``; the submission ``output.csv`` is written
  only with ``--write-submission`` after a complete, contract-valid run. Mock providers are refused here.
* ``--mode offline-baseline``: the EXPERIMENTAL deterministic benchmark (M02-T06), offline with the mock model.
  Outputs go to ``code/.work/offline/``; the submission ``output.csv`` is never written.
"""

from __future__ import annotations

import sys

if sys.version_info < (3, 11):  # tomllib and StrEnum need 3.11
    sys.stderr.write(f"Python 3.11+ is required (found {sys.version.split()[0]}).\n")
    raise SystemExit(1)

import argparse
import json
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent
if str(CODE_DIR) not in sys.path:  # allow running from any working directory
    sys.path.insert(0, str(CODE_DIR))

from agent import __version__  # noqa: E402
from agent.config import EXTERNAL_PROVIDERS, ConfigError, ModelRole, load_settings, redacted_summary  # noqa: E402
from agent.llm.providers import build_provider, gate_reason  # noqa: E402

EXIT_OK, EXIT_CONFIG, EXIT_NOT_IMPLEMENTED = 0, 2, 3


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="code/main.py", description="Campaign budget decision agent")
    p.add_argument("--config", help="Path to a settings TOML (default: code/config/settings.toml if present)")
    p.add_argument("--dry-run", action="store_true", help="Validate configuration and print a redacted report")
    p.add_argument("--mode", choices=("agent", "offline-baseline"), default="agent",
                   help="agent (default, not implemented yet) or the offline deterministic baseline")
    p.add_argument("--max-cases", type=int, help="Stop after this many new cases (resume later)")
    p.add_argument("--no-resume", action="store_true", help="Recompute every case instead of reusing stored rows")
    p.add_argument("--case", action="append", help="Run only this case (repeatable); agent mode")
    p.add_argument("--phases", default="creative,fast",
                   help="Agent phases (comma list). Production: creative,fast. Experimental LLM review: "
                        "creative,decide,evaluate,revise")
    p.add_argument("--write-submission", action="store_true",
                   help="Agent mode: copy a complete, contract-valid output to the repo-root output.csv")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        settings = load_settings(args.config)
    except ConfigError as exc:
        sys.stderr.write(f"Configuration error: {exc}\n")
        return EXIT_CONFIG

    if args.dry_run:
        report = redacted_summary(settings)
        report["version"] = __version__
        report["providers"] = {}
        for role in ModelRole:
            cfg = settings.models.for_role(role)
            provider = build_provider(role, settings)
            report["providers"][role.value] = {
                "configured": f"{cfg.provider.value}/{cfg.model}",
                "effective": type(provider).__name__,
                "can_reach_network": provider.can_reach_network,
                "gate": (
                    gate_reason(settings, cfg) or "open"
                    if cfg.provider in EXTERNAL_PROVIDERS
                    else "not applicable (offline provider)"
                ),
            }
        print(json.dumps(report, indent=2, sort_keys=True))
        return EXIT_OK

    if args.mode == "offline-baseline":
        from agent.pipeline import run_pipeline

        try:
            result = run_pipeline(settings, max_cases=args.max_cases, resume=not args.no_resume)
        except ValueError as exc:
            sys.stderr.write(f"Offline baseline refused: {exc}\n")
            return EXIT_CONFIG
        summary = result.model_dump(exclude={"processed", "skipped_resumed"})
        summary |= {"processed": len(result.processed), "skipped_resumed": len(result.skipped_resumed)}
        print(json.dumps(summary, indent=2))
        return EXIT_OK if (result.contract_ok or result.interrupted) and not result.failed else 1

    from agent.agent_pipeline import PHASES, run_agent
    from agent.llm.ollama import ModelUnavailableError

    phases = tuple(x.strip() for x in args.phases.split(",") if x.strip())
    if not set(phases) <= set(PHASES):
        sys.stderr.write(f"Unknown phase in {phases}; choose from {PHASES}\n")
        return EXIT_CONFIG
    try:
        result = run_agent(settings, case_ids=args.case, phases=phases, write_submission=args.write_submission)
    except (ValueError, ModelUnavailableError) as exc:
        sys.stderr.write(f"Agent mode cannot run: {exc}\n")
        return EXIT_CONFIG
    print(json.dumps(result.model_dump(), indent=2))
    return EXIT_OK if result.contract_ok is not False else 1


if __name__ == "__main__":
    raise SystemExit(main())
