"""Antenna geometry strategies. All coordinates and thicknesses are in mm."""

from abc import ABC, abstractmethod
from dataclasses import dataclass

import numpy as np


COPPER_SIGMA = 5.8e7
GEOMETRY_KEYS = (
    "width_substrate_mm", "substrate_length_mm", "substrate_height_mm",
    "patch_width_mm", "patch_length_mm", "patch_height_mm",
    "width_imp_line_mm", "length_imp_line_mm", "width_slot_mm",
    "length_slot_mm",
)


@dataclass(frozen=True)
class Port:
    x: float
    y: float
    width: float
    impedance: float = 50.0

    def bounds(self, height):
        return ([self.x - self.width / 2, self.y, 0],
                [self.x + self.width / 2, self.y, height])


class BaseAntennaTopology(ABC):
    """Subclass and register a geometry strategy through register_topology."""

    ports: list[Port]

    def board_bounds(self):
        """Return lower/upper board bounds, including substrate Z planes."""
        raise NotImplementedError("topology must define its board bounds")

    def __init__(self, config, kappa, epsilon_r):
        self.config = config
        self.kappa = kappa
        self.epsilon_r = epsilon_r
        self.active_port = 1

    @abstractmethod
    def build_geometry(self, CSX, mesh_hints):
        """Add materials and primitives to CSX using the mesh plan."""

    @abstractmethod
    def setup_ports(self, FDTD, CSX):
        """Create all terminated ports and excite self.active_port."""

    @abstractmethod
    def get_critical_edges(self):
        """Return XYZ coordinates which must be represented on the mesh."""


class PlanarTopology(BaseAntennaTopology):
    """Shared substrate and single-layer printed copper implementation."""

    def validate_layout(self, patch_overhang_mm=0.0):
        dimensions = (self.width, self.length, self.height, self.thickness)
        if not np.all(np.isfinite(dimensions)) or min(dimensions) <= 0:
            raise ValueError("board dimensions and copper thickness must be positive")
        half = np.array([self.width, self.length]) / 2
        copper_limit = half + [patch_overhang_mm, 0]
        for polygon in self.polygons:
            if (polygon.ndim != 2 or polygon.shape[1] != 2 or len(polygon) < 3
                    or not np.all(np.isfinite(polygon)) or np.any(abs(polygon) > copper_limit + 1e-9)):
                raise ValueError("each polygon needs >=3 finite XY vertices on the board")
            x, y = polygon.T
            if abs(x @ np.roll(y, 1) - y @ np.roll(x, 1)) < 1e-9:
                raise ValueError("polygon has zero signed area")
        for port in self.ports:
            start, stop = port.bounds(self.height)
            if (not np.all(np.isfinite([*start, *stop, port.impedance]))
                    or min(port.width, port.impedance) <= 0
                    or np.any(abs(np.array([start[:2], stop[:2]])) > half)):
                raise ValueError("port bounds must be on the board with positive width and impedance")
        if len({(port.x, port.y) for port in self.ports}) != len(self.ports):
            raise ValueError("port positions must be distinct")

    def board_bounds(self):
        return ([-self.width / 2, -self.length / 2, 0],
                [self.width / 2, self.length / 2, self.height])

    pec_patch = False
    foil_mm = 0.0
    sigma = COPPER_SIGMA

    def configure_copper(self, model, thickness, sigma):
        if not np.isfinite(sigma) or sigma <= 0:
            raise ValueError("EM_COPPER_SIGMA must be finite and positive")
        if not np.isfinite(thickness) or not (
                (model == "2d_sheet" and thickness == 0)
                or (model == "3d_solid" and thickness > 0)):
            raise ValueError("Use 2d_sheet with zero thickness or 3d_solid with positive thickness")
        self.foil_mm = thickness
        self.sigma = sigma

    def build_geometry(self, CSX, mesh_hints):
        lo, hi = self.board_bounds()
        CSX.AddMaterial("substrate", epsilon=self.epsilon_r, kappa=self.kappa).AddBox(
            lo, hi, priority=1)
        if self.foil_mm:
            copper = CSX.AddMaterial("copper", kappa=self.sigma)
            copper.AddBox([*lo[:2], -self.foil_mm], [*hi[:2], 0], priority=10)
            for polygon in self.polygons:
                copper.AddLinPoly(polygon.T, "z", self.height, self.foil_mm, priority=10)
            return
        copper = CSX.AddConductingSheet(
            "ground" if self.pec_patch else "copper",
            conductivity=self.sigma, thickness=self.thickness * 1e-3)
        copper.AddBox(lo, [*hi[:2], 0], priority=10)
        # P4 isolates the top conductor change. Keep ground loss identical to P1.
        top = CSX.AddMetal("PEC_patch_and_feed") if self.pec_patch else copper
        for polygon in self.polygons:
            top.AddPolygon(polygon.T, "z", self.height, priority=10)

    def setup_ports(self, FDTD, CSX):
        return [
            FDTD.AddLumpedPort(number, port.impedance, *port.bounds(self.height),
                               "z", excite=int(number == self.active_port), priority=20)
            for number, port in enumerate(self.ports, 1)
        ]

    def get_critical_edges(self):
        xy = np.concatenate(self.polygons)
        coordinates = [list(xy[:, 0]), list(xy[:, 1]), [0, self.height]]
        for port in self.ports:
            coordinates[0].append(port.x)
            for point in port.bounds(self.height):
                for axis, value in enumerate(point):
                    coordinates[axis].append(value)
        if self.foil_mm:
            coordinates[2].extend([-self.foil_mm, self.height + self.foil_mm])
        return coordinates


class SlottedPatchTopology(PlanarTopology):
    """Inset-fed rectangular patch with two slots flanking the centered feed."""

    def __init__(self, config, kappa, epsilon_r):
        super().__init__(config, kappa, epsilon_r)
        values = [float(config[key]) for key in GEOMETRY_KEYS]
        if not np.all(np.isfinite(values)) or min(values) <= 0:
            raise ValueError("all ten patch dimensions must be finite and positive")
        (self.width, self.length, self.height, width, length, self.thickness,
         feed_width, feed_length, slot_width, slot_length) = values
        patch_start = -length / 2
        inset_end = patch_start + slot_length
        self.pec_patch = config.get("pec_patch", False)
        # Case 2005 originally starts inside the inset. P5 tests an edge launch
        # while keeping the patch and inset fixed. The port follows the feed.
        feed_start = -self.length / 2 if config.get("edge_feed") else inset_end - feed_length
        self.feed_length = inset_end - feed_start
        half_feed = feed_width / 2
        slot_outer = half_feed + slot_width
        # A short feed may terminate inside the inset. Its far end still
        # joins the patch at inset_end, and the vertical port sits at feed_start.
        if slot_length >= length:
            raise ValueError(f"length_slot_mm={slot_length:g} must be below patch_length_mm={length:g}")
        if 2 * slot_outer >= width:
            raise ValueError(f"feed plus both slots span {2 * slot_outer:g} mm, "
                             f"requiring patch_width_mm above {2 * slot_outer:g} (got {width:g})")
        overhang = max(0.0, (width - self.width) / 2)
        if overhang > 1e-9 and config.get("allow_patch_overhang") is not True:
            raise ValueError(f"patch_width_mm={width:g} exceeds width_substrate_mm={self.width:g}; "
                             f"centered copper extends {(width - self.width) / 2:g} mm beyond each side")
        if length > self.length + 1e-9 or feed_start < -self.length / 2:
            raise ValueError(f"patch and feed span y=[{min(feed_start, patch_start):g}, {length / 2:g}] mm, "
                             f"board spans [{-self.length / 2:g}, {self.length / 2:g}] mm")

        # Counterclockwise union of the feed and the inset patch. A single
        # polygon avoids coincident primitive overlaps and internal seams.
        self.polygons = [np.array([
            [-half_feed, feed_start], [half_feed, feed_start],
            [half_feed, inset_end], [slot_outer, inset_end],
            [slot_outer, patch_start], [width / 2, patch_start],
            [width / 2, length / 2], [-width / 2, length / 2],
            [-width / 2, patch_start], [-slot_outer, patch_start],
            [-slot_outer, inset_end], [-half_feed, inset_end],
        ])]
        self.ports = [Port(0, feed_start, feed_width, float(config.get("impedance_ohm", 50)))]
        self.validate_layout(patch_overhang_mm=overhang)


class MultiBandMIMOAntennaTopology(PlanarTopology):
    """Board with arbitrary planar polygons and exactly two lumped feeds."""

    def __init__(self, config, kappa, epsilon_r):
        super().__init__(config, kappa, epsilon_r)
        self.width = float(config["width_substrate_mm"])
        self.length = float(config["substrate_length_mm"])
        self.height = float(config["substrate_height_mm"])
        self.thickness = float(config.get("patch_height_mm", 0.035))
        self.polygons = [np.asarray(polygon, dtype=float) for polygon in config["polygons_mm"]]
        self.ports = [Port(**{key: float(value) for key, value in spec.items()})
                      for spec in config["ports"]]
        if not self.polygons or len(self.ports) != 2:
            raise ValueError("MIMO requires at least one polygon and exactly two ports")
        self.validate_layout()


_TOPOLOGIES = {
    "slotted_patch": SlottedPatchTopology,
    "multiband_mimo": MultiBandMIMOAntennaTopology,
}


def register_topology(name, strategy):
    if name in _TOPOLOGIES or not issubclass(strategy, BaseAntennaTopology):
        raise ValueError("register a new name and a BaseAntennaTopology subclass")
    _TOPOLOGIES[name] = strategy


def create_topology(name, geometry, kappa, epsilon_r):
    return _TOPOLOGIES[name](geometry, kappa, epsilon_r)
