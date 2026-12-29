"""EC-FDTD setup, fixed-edge graded mesh, and sequential port solves."""

import json
import os
from dataclasses import dataclass
from math import ceil, prod
from pathlib import Path

import numpy as np
from scipy.constants import c, epsilon_0

from .topology import COPPER_SIGMA, create_topology


def resonance_indices(frequencies, reflection, bands):
    """Select the sampled reflection minimum separately in each requested band."""
    if not bands:
        return [int(np.argmin(abs(reflection)))]
    indices = []
    for low, high in bands:
        candidates = np.flatnonzero((frequencies >= low * 1e9) & (frequencies <= high * 1e9))
        if candidates.size == 0:
            raise ValueError(f'empty resonance window {low:g}–{high:g} GHz')
        indices.append(int(candidates[np.argmin(abs(reflection[candidates]))]))
    return list(dict.fromkeys(indices))


@dataclass(frozen=True)
class Material:
    epsilon_r: float
    loss_tangent: float

    def conductivity(self, frequency):
        return 2 * np.pi * frequency * epsilon_0 * self.epsilon_r * self.loss_tangent


MATERIALS = {"FR4": Material(4.4, 0.02), "RO4003C": Material(3.55, 0.0027)}
TIMESTEP_METHODS = {"rennigs": 3, "cfl": 1}


def _ratio(lines):
    cells = np.diff(lines)
    return float(np.max(np.maximum(cells[1:] / cells[:-1], cells[:-1] / cells[1:])))


def _tapered_mesh(knots, limits, point_limits):
    """Construct graded intervals with identical cell sizes at shared edges.

    The growing and shrinking envelopes bound the sum for a given cell count.
    Blending them reaches the precise interval length while preserving each
    neighbor-ratio inequality and both endpoint cell sizes.
    """
    gaps = np.diff(knots)
    endpoint = np.minimum(np.r_[gaps[0], gaps], np.r_[gaps, gaps[-1]]) / 6
    endpoint = np.minimum(endpoint, np.minimum(np.r_[limits[0], limits], np.r_[limits, limits[-1]]))
    endpoint = np.minimum(endpoint, point_limits)
    parts = [knots[:1]]
    log_ratio = np.log(1.24)
    for index, gap in enumerate(gaps):
        cap = limits[index]
        left, right = endpoint[index:index + 2]
        count = max(2, ceil(gap / cap), 1 + ceil(abs(np.log(left / right)) / log_ratio))
        while True:
            travel = np.arange(count) * log_ratio
            large = np.exp(np.minimum(np.log(cap), np.minimum(
                np.log(left) + travel, np.log(right) + travel[::-1])))
            large_sum = large.sum()
            if large_sum >= gap:
                break
            count += 1
        small = np.maximum(left * np.exp(-travel), right * np.exp(-travel[::-1]))
        small_sum = small.sum()
        if small_sum > gap:
            raise ValueError("mesh edges incompatible with the grading limit")
        fraction = (gap - small_sum) / (large_sum - small_sum)
        sizes = small + fraction * (large - small)
        parts.append(np.r_[knots[index] + np.cumsum(sizes[:-1]), knots[index + 1]])
    return np.concatenate(parts)


def _axis_mesh(critical, low, high, air_step, board_step, edge_step, board, slab=False):
    from CSXCAD.SmoothMeshLines import SmoothMeshLines

    fixed = np.unique(np.round([low, *critical, high], 9))
    if np.any(np.diff(fixed) < 1e-5):
        raise ValueError("distinct mesh edges are closer than 10 nm")
    inside = (fixed[:-1] >= board[0] - 1e-9) & (fixed[1:] <= board[1] + 1e-9)
    limits = np.where(inside, board_step, air_step)
    if slab:
        limits[inside] = np.minimum(limits[inside], (board[1] - board[0]) / 6)

    point_limits = np.full(len(fixed), edge_step)
    point_limits[[0, -1]] = air_step
    lines = _tapered_mesh(fixed, limits, point_limits)
    # Pass the completed fixed-edge grid through CSXCAD's smoothing utility.
    # The stricter local constraints have already been applied per interval.
    lines = SmoothMeshLines(lines, air_step, ratio=1.25, check_symmetry=False)
    max_step = air_step

    # The interior air margin is measured before the eight absorbing cells.
    cells = np.diff(lines)
    left = np.cumsum(np.minimum(max_step, cells[0] * 1.2 ** np.arange(1, 9)))
    right = np.cumsum(np.minimum(max_step, cells[-1] * 1.2 ** np.arange(1, 9)))
    lines = np.r_[lines[0] - left[::-1], lines, lines[-1] + right]
    if _ratio(lines) > 1.25 + 1e-9:
        raise RuntimeError("mesh grading exceeds 1.25")
    return lines


class RigorousPhysicsEngine:
    """One fresh CSX/FDTD model per incident port state."""

    def __init__(self, config):
        self.config = config
        self.settings = config["simulation"]
        self.options = config.get("postprocess", {})
        low, high = np.asarray(self.settings["frequency_ghz"], dtype=float) * 1e9
        points = int(self.settings.get("frequency_points", 401))
        if not np.all(np.isfinite([low, high])) or not 0 < low < high or points < 3:
            raise ValueError("frequency range must contain >=3 samples between positive limits")
        self.frequencies = np.linspace(low, high, points)
        self.center = (low + high) / 2
        material = config.get("material", "FR4")
        self.material = MATERIALS[material] if isinstance(material, str) else Material(**material)
        def parameter(name, default):
            return float(os.getenv(name, "").strip() or default)

        self.profile = config.get("patch_profile")
        if self.profile is not None and (
                self.profile not in ("p4", "p5") or config["topology"] != "slotted_patch"):
            raise ValueError("p4 and p5 require slotted_patch")
        default_er = 4.3 if self.profile else self.material.epsilon_r
        self.material = Material(parameter("EM_EPSILON_R", default_er),
                                 parameter("EM_TAN_DELTA", self.material.loss_tangent))
        self.mesh_ratio = parameter("EM_MESH_RATIO", 1)
        if not np.isfinite(self.mesh_ratio) or self.mesh_ratio <= 0:
            raise ValueError("EM_MESH_RATIO must be finite and positive")
        if not (np.isfinite(self.material.epsilon_r) and self.material.epsilon_r >= 1
                and np.isfinite(self.material.loss_tangent) and self.material.loss_tangent >= 0):
            raise ValueError("material requires epsilon_r >= 1 and nonnegative loss_tangent")
        self.kappa = self.material.conductivity(self.center)
        geometry = config["geometry"]
        if self.profile:
            geometry = {**geometry, "pec_patch": True, "edge_feed": self.profile == "p5"}
        if config.get("allow_patch_overhang") is True and config["topology"] == "slotted_patch":
            geometry = {**geometry, "allow_patch_overhang": True}
        self.topology = create_topology(config["topology"], geometry,
                                        self.kappa, self.material.epsilon_r)
        self.topology.configure_copper(
            (os.getenv("EM_METAL_MODEL", "").strip() or "2d_sheet").lower(),
            parameter("EM_COPPER_THICKNESS_MM", 0),
            parameter("EM_COPPER_SIGMA", COPPER_SIGMA))
        if self.profile and self.topology.foil_mm:
            raise ValueError("p4 and p5 require 2d_sheet with zero geometric thickness")
        self.steps = int(self.settings.get("max_timesteps", 150000))
        # Thin solid foil reduces the stable timestep by about 20x for Blind01.
        if self.topology.foil_mm and self.steps > 0:
            self.steps = max(self.steps, 1_000_000)
        self.end_criteria = float(self.settings.get("end_criteria", 1e-5))
        self.threads = int(self.settings.get("threads", min(os.cpu_count() or 1, 4)))
        if self.steps < 1 or not 0 < self.end_criteria < 1 or self.threads < 1:
            raise ValueError("invalid timestep, convergence or thread setting")
        self.timestep_method = self.settings.get("timestep_method", "rennigs")
        if self.timestep_method not in TIMESTEP_METHODS:
            raise ValueError("use timestep_method rennigs or cfl")

    def mesh(self):
        lo, hi = np.asarray(self.topology.board_bounds(), dtype=float)
        high = self.frequencies[-1]
        guided_mm = c * 1e3 / (high * np.sqrt(self.material.epsilon_r))
        spacing = float(self.settings.get("edge_cell_mm", 0.20))
        if not 0.15 <= spacing <= 0.25:
            raise ValueError("edge_cell_mm must be in [0.15, 0.25]")
        edge = min(spacing, guided_mm / 40)
        margin = c * 1e3 / (4 * self.frequencies[0])
        axes = [
            _axis_mesh([lo[i], hi[i], *critical], min([lo[i], *critical]) - margin,
                       max([hi[i], *critical]) + margin,
                       c * 1e3 / (high * 12 * self.mesh_ratio), guided_mm / (15 * self.mesh_ratio),
                       edge / self.mesh_ratio, (lo[i], hi[i]), slab=(i == 2))
            for i, critical in enumerate(self.topology.get_critical_edges())
        ]
        cell_count = prod(len(axis) - 1 for axis in axes)
        if cell_count > int(self.settings.get("max_cells", 20_000_000)):
            raise ValueError(f"mesh requires {cell_count:,} cells, exceeding simulation.max_cells")
        return axes

    def _add_monitors(self, csx, axes):
        lo, hi = self.topology.board_bounds()
        settings = self.options.get("fields")
        if not settings:
            return
        frequencies = np.atleast_1d(settings.get("frequency_ghz", self.center / 1e9)) * 1e9
        if not np.all((frequencies >= self.frequencies[0]) & (frequencies <= self.frequencies[-1])):
            raise ValueError("field monitor frequencies must be within the excitation band")
        edges = self.topology.get_critical_edges()
        plane_lo = [min([lo[i], *edges[i]]) for i in (0, 1)]
        plane_hi = [max([hi[i], *edges[i]]) for i in (0, 1)]
        for name, frequency_domain in (("time", False), ("frequency", True)):
            if not settings.get(name, frequency_domain):
                continue
            offset = 10 if frequency_domain else 0
            kwargs = {"frequency": frequencies} if frequency_domain else {}
            # Electric fields throughout the substrate and on the top plane.
            csx.AddDump(f"E_substrate_{name}", dump_type=offset, dump_mode=1, file_type=1, **kwargs).AddBox(lo, hi)
            csx.AddDump(f"E_patch_{name}", dump_type=offset, dump_mode=1, file_type=1, **kwargs).AddBox(
                [*plane_lo, hi[2]], [*plane_hi, hi[2]])
            # Store H above and below the sheet in one HDF5 volume. Compute
            # its tangential jump after the run in A/m.
            z = axes[2]
            index = int(np.argmin(abs(z - hi[2])))
            csx.AddDump(f"H_sheet_{name}", dump_type=offset + 1, dump_mode=1,
                        file_type=1, **kwargs).AddBox(
                [*plane_lo, z[index - 1]], [*plane_hi, z[index + 1]])

    def _simulate(self, path, axes, active, setup_only, far_frequencies=None):
        from CSXCAD import ContinuousStructure
        from openEMS import openEMS

        path.mkdir()
        fdtd = openEMS(NrTS=self.steps, EndCriteria=self.end_criteria,
                       TimeStepMethod=TIMESTEP_METHODS[self.timestep_method])
        csx = ContinuousStructure()
        fdtd.SetCSX(csx)
        fdtd.SetGaussExcite(self.center, (self.frequencies[-1] - self.frequencies[0]) / 2)
        fdtd.SetBoundaryCond(["PML_8"] * 6)
        grid = csx.GetGrid()
        grid.SetDeltaUnit(1e-3)
        for axis, lines in enumerate(axes):
            grid.AddLine(axis, lines)
        self.topology.active_port = active
        self.topology.build_geometry(csx, axes)
        ports = self.topology.setup_ports(fdtd, csx)
        box = None
        if far_frequencies is not None:
            box = fdtd.CreateNF2FFBox(start=[a[9] for a in axes],
                                      stop=[a[-10] for a in axes], frequency=far_frequencies)
        if active == 1 and far_frequencies is None:
            self._add_monitors(csx, axes)
        fdtd.Write2XML(str(path / "simulation.xml"))
        cwd = Path.cwd()
        try:
            result = fdtd.Run(str(path), setup_only=setup_only, numThreads=self.threads,
                              dump_statistics=True, exact_endcriteria=True)
        finally:
            os.chdir(cwd)
        if result not in (None, 0):
            raise RuntimeError(f"openEMS setup of port {active} returned {result}")
        if not setup_only:
            for port in ports:
                port.CalcPort(str(path), self.frequencies)
        return ports, box

    def run(self, output, setup_only=False):
        output = Path(output).resolve()
        output.mkdir(parents=True, exist_ok=True)
        axes = self.mesh()
        mesh_summary = {
            "epsilon_r": self.material.epsilon_r,
            "tan_delta": self.material.loss_tangent,
            "copper_sigma": self.topology.sigma,
            "metal_model": "3d_solid" if self.topology.foil_mm else "2d_sheet",
            "copper_thickness_mm": self.topology.foil_mm,
            "sheet_thickness_mm": None if self.topology.foil_mm else self.topology.thickness,
            "mesh_ratio": self.mesh_ratio,
            "max_timesteps": self.steps,
            "cells_xyz": [len(axis) - 1 for axis in axes],
            "max_adjacent_ratio_xyz": [_ratio(axis) for axis in axes],
            "dielectric_conductivity_s_m": self.kappa,
            "conductivity_reference_hz": self.center,
        }
        if self.config["topology"] == "slotted_patch":
            mesh_summary.update(
                patch_profile=self.profile or "original",
                patch_material="PEC" if self.topology.pec_patch else "copper",
                ground_material="copper",
                feed_length_mm=self.topology.feed_length,
                port_y_mm=self.topology.ports[0].y)
        (output / "mesh.json").write_text(json.dumps(mesh_summary, indent=2), encoding="utf-8")
        runs = []
        for active in range(1, len(self.topology.ports) + 1):
            sim_path = output / f"port_{active}"
            ports, _ = self._simulate(sim_path, axes, active, setup_only)
            if setup_only:
                continue
            near_path, box = None, None
            driven = ports[active - 1]
            if self.options.get("far_field", True):
                indices = resonance_indices(
                    self.frequencies, driven.uf_ref / driven.uf_inc,
                    self.options.get("resonance_bands_ghz"))
                # Replay the excitation with frequency-domain monitoring at
                # the observed minima. This avoids six broadband TD dumps.
                near_path = output / f"port_{active}_nf2ff"
                ports, box = self._simulate(near_path, axes, active, False,
                                            self.frequencies[indices])
            runs.append((sim_path, ports, near_path, box))
        return runs
