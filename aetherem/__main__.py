"""Command-line entry point for one or many full-wave verifications."""

import argparse
from pathlib import Path

from .runner import BatchVerificationRunner, load_config, read_cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("examples/default.yaml"))
    parser.add_argument("--allow-patch-overhang", action="store_true",
                        help="model centered patch copper extending beyond the substrate sides")
    parser.add_argument("--cases", type=Path, help="optimization JSON report or verification CSV")
    parser.add_argument("--registry", type=Path, help="model_registry.json")
    parser.add_argument("--trust-models", action="store_true",
                        help="allow deserialization of locally trusted model files")
    parser.add_argument("--output", type=Path, required=True, help="new or empty run directory")
    parser.add_argument("--setup-only", action="store_true", help="exercise native solver initialization")
    parser.add_argument("--no-far-field", action="store_true",
                        help="skip the second FDTD pass for NF2FF")
    parser.add_argument("--patch-profile", choices=("p4", "p5"),
                        help="PEC patch with original (p4) or board-edge (p5) feed")
    args = parser.parse_args()
    try:
        config = load_config(args.config)
        if args.patch_profile:
            config["patch_profile"] = args.patch_profile
            # The demo surrogate assumes the original copper topology.
            config["surrogate"] = {}
        if args.no_far_field:
            config.setdefault("postprocess", {})["far_field"] = False
        if args.allow_patch_overhang:
            config["allow_patch_overhang"] = True
        runner = BatchVerificationRunner(config, args.registry, args.trust_models)
        results = runner.run(read_cases(args.cases), args.output, args.setup_only)
    except (KeyError, OSError, ValueError) as error:
        parser.exit(2, f"error: {error}\n")
    return int(any(result["status"] == "timestep_limit" for result in results))


if __name__ == "__main__":
    raise SystemExit(main())
