"""Command-line interface for Alcaraz (``alcaraz`` / ``tennislab``).

Every subcommand is a thin wrapper over a function in the package; the legacy chain
commands delegate to tennislab.chain.runner, which is the only process that launches
stages.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from tennislab import __version__

CLI_DESCRIPTION = (
    "Alcaraz pre-match tennis probabilities, verified model bundle management, "
    "and reproducible benchmark workflows."
)
CHAIN_COMMANDS = ("print", "write-configs", "dry-run", "run", "report", "verify")
LIVE_COMMANDS = ("update", "fixture", "forecast", "ledger", "settle", "readiness")
BENCHMARK_COMMANDS = ("project", "forecast", "barrier", "report")
CURRENT_STEPS = ("table", "tune", "fit", "pool")


def _default_prog() -> str:
    argv0 = sys.argv[0] if sys.argv else ""
    if argv0 and Path(argv0).stem.lower() == "alcaraz":
        return "alcaraz"
    return "tennislab"


def _stdout_needs_ascii() -> bool:
    enc = getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        "┌─┐·█░→≥…—".encode(enc)
    except (LookupError, UnicodeEncodeError):
        return True
    return False


def build_parser(prog: str | None = None) -> argparse.ArgumentParser:
    resolved_prog = _default_prog() if prog is None else prog
    parser = argparse.ArgumentParser(prog=resolved_prog, description=CLI_DESCRIPTION)
    parser.add_argument("--version", action="version", version=f"{resolved_prog} {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)
    chain = subparsers.add_parser(
        "chain", help="drive a chain run stage by stage with a hash barrier"
    )
    chain.add_argument("chain_command", choices=CHAIN_COMMANDS)
    chain.add_argument("--config", required=True, help="the chain configuration (JSON)")
    chain.add_argument("--from", dest="start")
    chain.add_argument("--to", dest="stop")
    chain.add_argument("--include-report", action="store_true")
    reproduce = subparsers.add_parser(
        "reproduce-small", help="reproduce one headline number from the committed sample"
    )
    reproduce.add_argument(
        "--scenario",
        choices=("base", "tier", "tier_entry", "current", "v5"),
        default="base",
        help="the committed sample to reproduce: base (data/sample), tier (data/sample_tier), "
        "tier_entry (the tier sample with the ARMS01 entry/level block), current (the "
        "tier_entry run followed by the all-tier table, the all-tier model and the pool), or "
        "v5 (Alcaraz 5.0 synthetic end-to-end replay, fit, and prediction)",
    )
    reproduce.add_argument(
        "--pin",
        action="store_true",
        help="write the sample's expected.json from this run instead of comparing against it",
    )
    # No abbreviations: "--run" used to resolve to "--runs", whose repeated use kept only
    # the last value, so a second run root silently replaced the first.
    ladder = subparsers.add_parser(
        "report", help="reporting over completed runs", allow_abbrev=False
    )
    ladder.add_argument("--ladder", action="store_true", help="the per-tour, per-year model ladder")
    ladder.add_argument(
        "--runs",
        nargs="*",
        action="extend",
        default=[],
        metavar="TOUR=RUN_ROOT",
        help="completed run roots, e.g. ATP=data/runs/atp_tier01/run; repeatable",
    )
    ladder.add_argument(
        "--run",
        dest="runs",
        action="append",
        metavar="TOUR=RUN_ROOT",
        help="one completed run root; repeatable and accumulated with --runs",
    )
    for name in LIVE_COMMANDS:
        subparsers.add_parser(name, help=f"live commands: tennislab {name} --help", add_help=False)
    benchmark = subparsers.add_parser(
        "benchmark", help="run the barrier-separated benchmark workflow"
    )
    benchmark.add_argument("benchmark_command", choices=BENCHMARK_COMMANDS)
    benchmark.add_argument("--config", required=True, help="the benchmark configuration (JSON)")
    benchmark.add_argument("--attempt", help="immutable attempt id (not used by project)")
    current = subparsers.add_parser(
        "current",
        help="legacy Alcaraz 2.0: all-tier table, filter tuning, all-tier model and pool",
    )
    current.add_argument("step", choices=CURRENT_STEPS)
    current.add_argument("--config", required=True, help="the step's configuration (JSON)")
    campaign = subparsers.add_parser(
        "campaign", help="run the separately frozen campaign forecast/barrier/report interface"
    )
    campaign.add_argument("campaign_command", choices=("forecast", "barrier", "report", "verify"))
    campaign.add_argument("--config", required=True)
    campaign.add_argument("--output", required=True)
    campaign.add_argument("--execute-frozen-real", action="store_true")
    predict = subparsers.add_parser(
        "predict",
        help="predict match win probability, BO3 props, and aggregate completion risk (Alcaraz 5.0)",
    )
    predict.add_argument("player_a", nargs="?", help="first player name (e.g. 'Alcaraz')")
    predict.add_argument("player_b", nargs="?", help="second player name (e.g. 'Sinner')")
    predict.add_argument(
        "--surface",
        default=None,
        help="court surface: hard, clay, grass, or carpet (default: the --tournament's own "
        "surface; hard when no tournament is named)",
    )
    predict.add_argument(
        "--best-of",
        type=int,
        choices=(3, 5),
        default=None,
        help="match format (default: 5 for men's Grand Slams when --tier tour, else 3)",
    )
    indoor_group = predict.add_mutually_exclusive_group()
    indoor_group.add_argument("--indoor", dest="indoor", action="store_true", default=None)
    indoor_group.add_argument("--outdoor", dest="indoor", action="store_false")
    predict.add_argument("--tournament", default=None, help="optional tournament name")
    predict.add_argument("--date", default=None, help="match date YYYY-MM-DD (default: cutoff + 1)")
    predict.add_argument(
        "--tier", choices=("tour", "challenger", "qualifying"), default="tour", help="draw tier"
    )
    predict.add_argument("--round", dest="round_name", default="R32", help="round label (e.g. R32)")
    bundle_group = predict.add_mutually_exclusive_group()
    bundle_group.add_argument(
        "--model-dir", default=None, help="path to V5 model bundle (default: data/models/v5)"
    )
    bundle_group.add_argument(
        "--demo",
        action="store_true",
        help="use the committed MIT synthetic demo bundle (data/sample_v5; zero real player data)",
    )
    predict.add_argument("--json", dest="as_json", action="store_true", help="emit JSON output")
    predict.add_argument(
        "--file",
        dest="batch_file",
        default=None,
        help="CSV of matches (columns: player_a, player_b, plus optional surface/best_of/indoor/...)",
    )
    train_v5 = subparsers.add_parser(
        "train-v5",
        help="train and save a local Alcaraz 5.0 bundle from a Sackmann-layout archive",
    )
    train_v5.add_argument("--archive", required=True, help="path to archive .tar.gz or directory")
    train_v5.add_argument("--output", default="data/models/v5", help="output bundle directory")
    train_v5.add_argument("--min-year", type=int, default=1991, help="earliest archive season")
    train_v5.add_argument("--max-year", type=int, default=2025, help="latest archive season")
    train_v5.add_argument(
        "--cutoff-date", default=None, help="snapshot cutoff YYYY-MM-DD (default: <max-year>-12-30)"
    )
    train_v5.add_argument("--panel", default=None, help="optional REFIT panel.csv for match dates")
    train_v5.add_argument(
        "--tier-results", default=None, help="optional tier_results.csv(.gz) for lower-tier dates"
    )
    train_v5.add_argument(
        "--format-panel",
        default=None,
        help="optional format_corrections/panel.csv for indoor flags",
    )
    train_v5.add_argument(
        "--windows", nargs="+", type=int, default=[8, 12, 16], help="training window lengths (yrs)"
    )
    train_v5.add_argument("--threads", type=int, default=4, help="CatBoost worker threads")
    train_v5.add_argument("--no-rankings", action="store_true", help="skip ranking CSV files")
    train_v5.add_argument(
        "--no-calibration", action="store_true", help="skip trailing 3-season slope calibration"
    )
    train_v5.add_argument(
        "--keep-recent-years",
        type=int,
        default=None,
        help="retain only players active within the last N years before cutoff",
    )
    train_v5.add_argument(
        "--allow-post-2025",
        action="store_true",
        help="explicitly opt in to reading 2026+ archive files (sealed by default)",
    )
    from tennislab.alltier.pull_weights import add_pull_weights_subparser
    from tennislab.alltier.update_v5 import add_update_v5_subparser

    add_pull_weights_subparser(subparsers)
    add_update_v5_subparser(subparsers)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in LIVE_COMMANDS:
        from tennislab.live import cli as live_cli

        return live_cli.main(argv)
    args = build_parser().parse_args(argv)
    if args.command == "chain":
        from tennislab.chain import runner

        forwarded = [args.chain_command, "--config", args.config]
        if args.start:
            forwarded += ["--from", args.start]
        if args.stop:
            forwarded += ["--to", args.stop]
        if args.include_report:
            forwarded.append("--include-report")
        return runner.main(forwarded)
    if args.command == "reproduce-small":
        from tennislab import reproduce

        forwarded = ["--scenario", args.scenario] if args.scenario != "base" else []
        return reproduce.main([*forwarded, "--pin"] if args.pin else forwarded)
    if args.command == "report":
        if not args.ladder:
            print("tennislab report: pass --ladder", file=sys.stderr)
            return 2
        from tennislab.evaluation import ladder

        forwarded: list[str] = []
        for item in args.runs:
            forwarded += ["--run", item]
        return ladder.main(forwarded)
    if args.command == "benchmark":
        import json

        from tennislab.benchmark import workflow

        if args.benchmark_command == "project":
            print(
                json.dumps(workflow.project(args.config), indent=2, sort_keys=True, allow_nan=False)
            )
            return 0
        if not args.attempt:
            parser = build_parser()
            parser.error(f"benchmark {args.benchmark_command} requires --attempt")
        function = getattr(workflow, args.benchmark_command)
        destination = function(args.config, args.attempt)
        print(destination)
        return 0
    if args.command == "current":
        from tennislab.alltier import cli as current_cli

        return current_cli.main([args.step, "--config", args.config])
    if args.command == "campaign":
        from tennislab.campaign import runner as campaign_runner

        forwarded = [
            args.campaign_command,
            "--config",
            args.config,
            "--output",
            args.output,
        ]
        if args.execute_frozen_real:
            forwarded.append("--execute-frozen-real")
        return campaign_runner.main(forwarded)
    if args.command == "predict":
        return _cmd_predict(args)
    if args.command == "train-v5":
        return _cmd_train_v5(args)
    if args.command == "pull-weights":
        from tennislab.alltier.pull_weights import run_pull_weights_cli

        return run_pull_weights_cli(args)
    if args.command == "update-v5":
        from tennislab.alltier.update_v5 import run_update_v5_cli

        return run_update_v5_cli(args)
    return 2


def _parse_bool_cell(value: str | None) -> bool | None:
    if value is None:
        return None
    text = value.strip().lower()
    if not text:
        return None
    if text in ("1", "true", "yes", "y", "indoor"):
        return True
    if text in ("0", "false", "no", "n", "outdoor"):
        return False
    raise ValueError(f"invalid indoor flag in CSV: {value!r}")


def _cmd_predict(args: argparse.Namespace) -> int:
    import csv
    import json
    import os
    from pathlib import Path

    from tennislab.alltier import tournaments_v5
    from tennislab.alltier.ensemble_v5 import V5Bundle, resolve_bundle_dir
    from tennislab.alltier.format_v5 import format_match_card, format_resolution_error
    from tennislab.alltier.state_v5 import PlayerResolutionError
    from tennislab.chain.common import ChainError

    if args.batch_file is not None and (args.player_a is not None or args.player_b is not None):
        build_parser().error("cannot combine --file with positional PLAYER_A and PLAYER_B")
    if args.batch_file is not None and not args.batch_file.strip():
        build_parser().error("--file path cannot be empty")
    if args.batch_file is None and (not args.player_a or not args.player_b):
        build_parser().error("predict requires PLAYER_A and PLAYER_B (or --file matches.csv)")
    try:
        bundle_dir = resolve_bundle_dir(args.model_dir, demo=args.demo)
    except ValueError as error:
        print(f"alcaraz predict: {error}", file=sys.stderr)
        return 2
    if not (bundle_dir / "manifest.json").is_file():
        print(
            f"alcaraz predict: no model bundle found at {bundle_dir}.\n"
            "Download the latest verified bundle:  alcaraz pull-weights\n"
            "Or try the committed synthetic demo:  alcaraz predict 'Player A' 'Player B' --demo\n"
            "Or train a local bundle:              alcaraz train-v5 --archive <path>",
            file=sys.stderr,
        )
        return 2
    try:
        bundle = V5Bundle.load(bundle_dir)
    except (ChainError, ValueError, OSError) as error:
        print(f"alcaraz predict: {error}", file=sys.stderr)
        return 2

    def _note_surface(surface: str | None, tournament: str | None, tier: str) -> None:
        name = tournaments_v5.canonical_name(tournament)
        usual = tournaments_v5.TOURNEY_SURFACE.get(name or "")
        if surface and usual and tier != "challenger" and surface.strip().lower() != usual.lower():
            print(
                f"alcaraz predict: note: {tournament} is played on {usual.lower()}; "
                f"using {surface.strip().lower()} as you asked",
                file=sys.stderr,
            )

    use_color = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
    ascii_only = _stdout_needs_ascii()

    def _demo_hint() -> str:
        if args.demo or bundle.manifest.get("is_demo"):
            names = sorted(e.name for e in bundle.directory.by_id.values() if e.name)
            if names:
                return f"\nDemo bundle players: {', '.join(names)}"
        return ""

    try:
        if args.batch_file is not None:
            path = Path(args.batch_file)
            if not path.is_file():
                print(f"alcaraz predict: file not found: {path}", file=sys.stderr)
                return 2
            results = []
            with path.open(newline="", encoding="utf-8-sig") as handle:
                reader = csv.DictReader(handle)
                fields = reader.fieldnames or []
                if "player_a" not in fields or "player_b" not in fields:
                    print(
                        "alcaraz predict: CSV must contain 'player_a' and 'player_b' columns",
                        file=sys.stderr,
                    )
                    return 2
                for row_num, row in enumerate(reader, start=2):
                    pa = (row.get("player_a") or "").strip()
                    pb = (row.get("player_b") or "").strip()
                    if not pa and not pb:
                        continue
                    try:
                        bo_cell = (row.get("best_of") or "").strip()
                        ind_cell = _parse_bool_cell(row.get("indoor"))
                        row_tier = (row.get("tier") or args.tier).strip() or args.tier
                        row_tourn = (row.get("tournament") or "").strip() or args.tournament
                        row_surface = (row.get("surface") or "").strip() or args.surface
                        _note_surface(row_surface, row_tourn, row_tier)
                        pred = bundle.predict(
                            pa,
                            pb,
                            surface=row_surface,
                            best_of=int(bo_cell) if bo_cell else args.best_of,
                            indoor=args.indoor if ind_cell is None else ind_cell,
                            tournament=row_tourn,
                            match_date=(row.get("date") or "").strip() or args.date,
                            tier=row_tier,
                            round_name=(row.get("round") or args.round_name).strip()
                            or args.round_name,
                        )
                    except PlayerResolutionError as error:
                        msg = format_resolution_error(
                            error.query, error.suggestions, ambiguous=error.ambiguous
                        )
                        print(
                            f"alcaraz predict: row {row_num}: {msg}{_demo_hint()}",
                            file=sys.stderr,
                        )
                        return 2
                    except (ValueError, ChainError) as error:
                        print(f"alcaraz predict: row {row_num}: {error}", file=sys.stderr)
                        return 2
                    results.append(pred.to_dict())
            if args.as_json:
                print(json.dumps(results, indent=2, allow_nan=False))
            else:
                print(
                    "\n\n".join(
                        format_match_card(r, color=use_color, ascii_only=ascii_only)
                        for r in results
                    )
                )
            return 0

        _note_surface(args.surface, args.tournament, args.tier)
        pred = bundle.predict(
            args.player_a,
            args.player_b,
            surface=args.surface,
            best_of=args.best_of,
            indoor=args.indoor,
            tournament=args.tournament,
            match_date=args.date,
            tier=args.tier,
            round_name=args.round_name,
        )
        payload = pred.to_dict()
        if args.as_json:
            print(json.dumps(payload, indent=2, allow_nan=False))
        else:
            print(format_match_card(payload, color=use_color, ascii_only=ascii_only))
        return 0
    except PlayerResolutionError as error:
        print(
            format_resolution_error(error.query, error.suggestions, ambiguous=error.ambiguous)
            + _demo_hint(),
            file=sys.stderr,
        )
        return 2
    except (ValueError, ChainError, OSError, csv.Error) as error:
        print(f"alcaraz predict: {error}", file=sys.stderr)
        return 2


def _cmd_train_v5(args: argparse.Namespace) -> int:
    import csv
    import json
    import tarfile

    from catboost import CatBoostError

    from tennislab.alltier.ensemble_v5 import train_v5_bundle
    from tennislab.chain.common import ChainError

    try:
        bundle = train_v5_bundle(
            args.archive,
            args.output,
            min_year=args.min_year,
            max_year=args.max_year,
            cutoff_date=args.cutoff_date,
            panel_path=args.panel,
            tier_results_path=args.tier_results,
            format_panel_path=args.format_panel,
            windows=tuple(args.windows),
            threads=args.threads,
            include_rankings=not args.no_rankings,
            fit_calibration_slopes=not args.no_calibration,
            keep_recent_years=args.keep_recent_years,
            allow_post_2025=args.allow_post_2025,
        )
    except (
        ChainError,
        ValueError,
        FileNotFoundError,
        OSError,
        tarfile.TarError,
        csv.Error,
        CatBoostError,
    ) as error:
        print(f"alcaraz train-v5: {error}", file=sys.stderr)
        return 2
    print(
        json.dumps(
            {
                "status": "ok",
                "output": str(args.output),
                "model_version": bundle.manifest["model_version"],
                "data_cutoff": bundle.data_cutoff,
                "max_year": bundle.manifest["max_year"],
                "n_players": len(bundle.directory.by_id),
                "windows": bundle.manifest["windows"],
                "rows_loaded": bundle.manifest["rows_loaded"],
            },
            indent=2,
            sort_keys=True,
            allow_nan=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
