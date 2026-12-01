"""Run one report or a sequential verification queue with per-case artifacts."""

import csv
import json
from pathlib import Path

import yaml

from .physics import RigorousPhysicsEngine
from .postprocess import AdvancedPostProcessor, write_csv
from .surrogate import predict_curves


def load_config(path):
    path = Path(path).resolve()
    with path.open(encoding="utf-8") as stream:
        config = yaml.safe_load(stream)
    if not isinstance(config, dict):
        raise ValueError("configuration must be a mapping")
    surrogate = config.get("surrogate", {})
    if surrogate.get("registry"):
        surrogate["registry"] = str(path.parent / surrogate["registry"])
    return config


def _record(item, index):
    geometry = item.get("geometry", item.get("parameters", item.get("best_params")))
    if geometry is None:
        geometry = {key: value for key, value in item.items()
                    if key not in {"case_id", "topology", "material"} and value not in ("", None)}
    config = {"geometry": geometry}
    for key in ("topology", "material"):
        if item.get(key):
            config[key] = item[key]
    return str(item.get("case_id") or f"case_{index:04}"), config


def read_cases(path):
    if path is None:
        return [("default", {})]
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        if Path(path).suffix.lower() == ".csv":
            records = list(csv.DictReader(stream))
        else:
            data = json.load(stream)
            records = data.get("cases", [data]) if isinstance(data, dict) else data
    if not records:
        raise ValueError("verification queue is empty")
    return [_record(record, index) for index, record in enumerate(records, 1)]


class BatchVerificationRunner:
    def __init__(self, config, registry=None, trust_models=False):
        self.config = config
        self.registry = registry
        self.trust_models = trust_models

    def run(self, cases, output, setup_only=False):
        output = Path(output).resolve()
        if output.exists() and any(output.iterdir()):
            raise FileExistsError(f"choose an empty output directory: {output}")
        output.mkdir(parents=True, exist_ok=True)
        results = []
        for index, (name, override) in enumerate(cases, 1):
            path = output / f"case_{index:04}"
            row = {"case_id": name, "artifact_directory": path.name}
            print(f"[{index}/{len(cases)}] {name}", flush=True)
            try:
                config = {**self.config, **override}
                engine = RigorousPhysicsEngine(config)
                estimates = {} if setup_only else predict_curves(
                    config["geometry"], engine.frequencies, config.get("surrogate", {}),
                    self.registry, self.trust_models)
                result = engine.run(path, setup_only)
                row["status"] = "setup_only" if setup_only else "complete"
                if not setup_only:
                    summary = AdvancedPostProcessor(engine).process(result, path, estimates)
                    row.update({key: summary[key] for key in ("resonance_mhz", "s11_min_db")})
                    row["hit_timestep_limit"] = any(
                        port["hit_timestep_limit"]
                        or port.get("nf2ff_run", {}).get("hit_timestep_limit", False)
                        for port in summary["ports"])
                    row["matched_bands"] = json.dumps(summary["matched_bands"])
                    if summary["matched_bands"]:
                        widest = max(summary["matched_bands"], key=lambda band: band["bandwidth_mhz"])
                        row["widest_bandwidth_mhz"] = widest["bandwidth_mhz"]
                        row["widest_bandwidth_percent"] = widest["bandwidth_percent"]
                    for model, metrics in summary["surrogate"].items():
                        row.update({f"{model}_{key}": value for key, value in metrics.items()})
                    primary = summary["ports"][0].get("far_field", [])
                    if primary:
                        for key in ("directivity_dbi", "realized_gain_dbi", "radiation_efficiency_percent"):
                            row[key] = primary[0][key]
                    print(f"  S11 minimum {row['s11_min_db']:.2f} dB at {row['resonance_mhz']:.2f} MHz")
                    for band in summary["matched_bands"]:
                        print(f"  −10 dB bandwidth {band['bandwidth_mhz']:.2f} MHz "
                              f"({band['bandwidth_percent']:.2f}%)")
                    if not summary["matched_bands"]:
                        print("  No −10 dB matched interval in sweep")
                    for model, metric in summary["surrogate"].items():
                        print(f"  {model} Δf {metric['resonance_error_mhz']:+.2f} MHz, "
                              f"ΔS11 {metric['minimum_error_db']:+.2f} dB, RMSE {metric['rmse_db']:.2f} dB")
                    if row["hit_timestep_limit"]:
                        row["status"] = "timestep_limit"
                        print("  Timestep limit reached. Treat extracted metrics as provisional.")
            except Exception as error:
                row.update(status="failed", error=f"{type(error).__name__}: {error}")
                print(f"  {row['error']}", flush=True)
            results.append(row)
            # Refresh the durable summary after each case so long batches
            # expose completed work even when a later solver run is stopped.
            temporary = output / ".summary.tmp"
            write_csv(temporary, results)
            temporary.replace(output / "em_validation_summary.csv")
        return results
