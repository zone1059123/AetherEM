"""Explicit metadata for model units, feature order, and prediction layout."""

import json
from pathlib import Path

import numpy as np


def _demo_curve(geometry, frequencies):
    from sklearn.neighbors import KNeighborsRegressor

    # Learn a toy response from synthetic training samples. This exercises
    # model inference without distributing a calibrated research model.
    detuning = np.linspace(-500, 500, 40001)
    response = -1 - 22 / (1 + detuning ** 2)
    model = KNeighborsRegressor(n_neighbors=3, weights="distance")
    model.fit(detuning[:, None], response)
    center = 2.45e9 * 29 / float(geometry["patch_length_mm"])
    return model.predict(((frequencies - center) / 65e6)[:, None])


def _model_output(spec, directory, features):
    file = directory / spec["path"]
    kind = spec.get("backend", "joblib")
    if kind == "joblib":
        import joblib

        return joblib.load(file).predict(features)
    if kind == "torchscript":
        import torch

        model = torch.jit.load(str(file), map_location="cpu").eval()
        with torch.inference_mode():
            return model(torch.as_tensor(features, dtype=torch.float32)).cpu().numpy()
    raise ValueError(f"unsupported surrogate backend {kind!r}")


def predict_curves(geometry, frequencies, options, registry_override, trust_models):
    curves = {}
    if options.get("demo", False) and registry_override is None:
        curves["Synthetic demo"] = _demo_curve(geometry, frequencies)
    path = registry_override or options.get("registry")
    if not path:
        return curves
    if not trust_models:
        raise ValueError("pass --trust-models only for model artifacts you trust")
    registry = Path(path).resolve()
    with registry.open(encoding="utf-8") as stream:
        specs = json.load(stream)["models"]
    for spec in specs:
        name = spec["name"]
        if name in curves or name in {"openEMS", "frequency_hz", "openems_db"}:
            raise ValueError(f"duplicate or reserved model name {name!r}")
        features = np.array([float(geometry[key]) for key in spec["features"]])
        mode = spec["mode"]
        if mode == "pointwise":
            matrix = np.broadcast_to(features, (len(frequencies), len(features)))
            position = int(spec.get("frequency_feature_index", len(features)))
            if not 0 <= position <= len(features):
                raise ValueError("frequency_feature_index is outside the feature vector")
            units = {"Hz": 1, "MHz": 1e6, "GHz": 1e9}
            values = frequencies / units[spec.get("input_frequency_unit", "GHz")]
            matrix = np.column_stack((matrix[:, :position], values, matrix[:, position:]))
        elif mode == "curve":
            matrix = features[None, :]
        else:
            raise ValueError(f"unsupported surrogate mode {mode!r}")
        curve = np.asarray(_model_output(spec, registry.parent, matrix))
        if curve.ndim > 2 or (curve.ndim == 2 and 1 not in curve.shape):
            raise ValueError(f"{name}: expected one reflection value per frequency")
        curve = curve.reshape(-1)
        output_unit = spec.get("output_unit", "db")
        if output_unit == "linear":
            from .postprocess import db

            curve = db(curve)
        elif output_unit != "db" or np.iscomplexobj(curve):
            raise ValueError(f"{name}: invalid dB output")
        if mode == "curve":
            native = np.asarray(spec["output_frequencies_ghz"], dtype=float) * 1e9
            if (native.ndim != 1 or len(native) < 2 or native.shape != curve.shape
                    or not np.all(np.isfinite(native)) or not np.all(np.diff(native) > 0)
                    or native[0] > frequencies[0] or native[-1] < frequencies[-1]):
                raise ValueError(f"{name}: model frequency grid must cover the simulation sweep")
            curve = np.interp(frequencies, native, curve)
        if curve.shape != frequencies.shape or not np.all(np.isfinite(curve)):
            raise ValueError(f"{name}: expected {len(frequencies)} finite predictions")
        curves[name] = curve
    return curves
