"""Circuit metrics, NF2FF, and ParaView rectilinear-grid exports."""

import csv
import json
from math import log10

import matplotlib
import numpy as np

matplotlib.use("Agg")
from matplotlib import pyplot as plt

from .physics import resonance_indices


def db(values):
    return 20 * np.log10(np.maximum(abs(values), 1e-15))


def write_csv(path, rows):
    rows = list(rows)
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def match_bands(frequencies, reflection_db, threshold=-10):
    """Return contiguous matched intervals using interpolated dB crossings."""
    passed = reflection_db <= threshold
    boundaries = np.flatnonzero(np.diff(passed))
    crossings = [
        frequencies[i] + (threshold - reflection_db[i])
        * (frequencies[i + 1] - frequencies[i]) / (reflection_db[i + 1] - reflection_db[i])
        for i in boundaries
    ]
    if passed[0]:
        crossings.insert(0, frequencies[0])
    if passed[-1]:
        crossings.append(frequencies[-1])
    return [
        {"start_hz": float(low), "stop_hz": float(high),
         "bandwidth_mhz": float((high - low) / 1e6),
         "bandwidth_percent": float(200 * (high - low) / (high + low)),
         "sweep_limited": bool(low == frequencies[0] or high == frequencies[-1])}
        for low, high in zip(crossings[::2], crossings[1::2]) if high > low
    ]


def run_limit_status(path, configured_steps):
    stats = (path / "openEMS_stats.txt").read_text(encoding="utf-8").splitlines()
    actual = int(stats[2].split()[0])
    return {"timesteps": actual, "timestep_s": float(stats[1].split()[0]),
            "hit_timestep_limit": actual >= configured_steps}


def plot_curves(output, frequencies, measured, estimates):
    fig, axis = plt.subplots(figsize=(9, 5), constrained_layout=True)
    ghz = frequencies / 1e9
    for label, values in {"openEMS": measured, **estimates}.items():
        axis.plot(ghz, values, label=label)
        i = int(np.argmin(values))
        axis.scatter(ghz[i], values[i], s=14)
        axis.annotate(f"{ghz[i]:.3f} GHz\n{values[i]:.1f} dB",
                      (ghz[i], values[i]), textcoords="offset points", xytext=(5, 7))
    axis.axhline(-10, color="grey", linestyle="--", label="−10 dB")
    axis.set(xlabel="Frequency (GHz)", ylabel="S11 (dB)")
    axis.grid(alpha=0.25)
    axis.legend()
    fig.savefig(output, dpi=240)
    plt.close(fig)


def _write_vtr(path, coordinates, data, name, sample):
    """Write vectors in VTK point order, with x as the fastest axis."""
    extent = " ".join(f"0 {len(axis) - 1}" for axis in coordinates)
    samples = {name: data.real}
    if np.iscomplexobj(data):
        samples = {f"{name} real": data.real, f"{name} imag": data.imag}
    with path.open("w", encoding="utf-8") as stream:
        stream.write(f'<VTKFile type="RectilinearGrid" version="1.0" byte_order="LittleEndian">\n'
                     f'<RectilinearGrid WholeExtent="{extent}">\n'
                     '<FieldData><DataArray type="Float64" Name="sample_hz_or_s" '
                     f'NumberOfTuples="1" format="ascii">{sample:.12g}</DataArray></FieldData>\n'
                     f'<Piece Extent="{extent}"><PointData>\n')
        for label, vector in samples.items():
            stream.write(f'<DataArray type="Float64" Name="{label}" NumberOfComponents="3" '
                         'format="ascii">\n')
            np.savetxt(stream, vector.transpose(3, 2, 1, 0).reshape(-1, 3), fmt="%.8e")
            stream.write('</DataArray>\n')
        stream.write('</PointData><Coordinates>\n')
        for axis in coordinates:
            stream.write('<DataArray type="Float64" format="ascii">\n')
            np.savetxt(stream, axis, fmt="%.9e")
            stream.write('</DataArray>\n')
        stream.write('</Coordinates></Piece></RectilinearGrid></VTKFile>\n')


class AdvancedPostProcessor:
    def __init__(self, engine):
        self.engine = engine
        self.frequency = engine.frequencies

    def circuit(self, result, output):
        count = len(result)
        s = np.zeros((count, count, len(self.frequency)), dtype=complex)
        columns = {"frequency_hz": self.frequency}
        for driven, (_, ports, _, _) in enumerate(result):
            reference = ports[driven]
            incident = reference.uf_inc / np.sqrt(reference.Z_ref)
            if not np.all(np.isfinite(incident)) or np.any(abs(incident) < np.max(abs(incident)) * 1e-10) or not np.any(incident):
                raise ValueError(f"port {driven + 1} has inadequate incident signal across the sweep")
            for observed, port in enumerate(ports):
                wave = port.uf_ref / np.sqrt(port.Z_ref)
                s[observed, driven] = wave / incident
                label = f"s{observed + 1}{driven + 1}"
                columns.update({label + "_db": db(s[observed, driven]),
                                label + "_real": s[observed, driven].real,
                                label + "_imag": s[observed, driven].imag})
            gamma = abs(s[driven, driven])
            vswr = np.full(len(gamma), np.inf)
            np.divide(1 + gamma, 1 - gamma, out=vswr, where=gamma < 1)
            impedance = np.full(len(gamma), np.nan + 1j * np.nan)
            np.divide(reference.uf_tot, reference.if_tot, out=impedance, where=reference.if_tot != 0)
            label = f"port{driven + 1}"
            columns.update({label + "_vswr": vswr, label + "_r_ohm": impedance.real,
                            label + "_x_ohm": impedance.imag})
        if not np.all(np.isfinite(s)):
            raise ValueError("nonfinite scattering coefficients in port data")
        if self.engine.options.get("circuit_csv", True):
            write_csv(output / "circuit.csv",
                      (dict(zip(columns, row)) for row in zip(*columns.values())))
        return s

    def far_field(self, path, box, ports, drive_index, indices, output):
        step = int(self.engine.options.get("far_field_step_deg", 5))
        if step <= 0 or 90 % step:
            raise ValueError("far_field_step_deg must be a positive divisor of 90")
        theta = np.arange(0, 181, step, dtype=float)
        phi = np.arange(0, 361, step, dtype=float)
        bounds = np.asarray(self.engine.topology.board_bounds(), dtype=float)
        center = (bounds.mean(axis=0) * 1e-3).tolist()
        for side in range(6):
            for field in ("E", "H"):
                file = path / f"nf2ff_{field}_{side}.h5"
                if not file.is_file() or file.stat().st_size == 0:
                    raise FileNotFoundError(f"missing NF2FF face {file}")
        far = box.CalcNF2FF(str(path), self.frequency[indices], theta, phi,
                            center=center, read_cached=False)
        driven = ports[drive_index]
        summary = []
        for index, i in enumerate(indices):
            radiated = float(far.Prad[index])
            incident = float(driven.P_inc[i])
            accepted = float(sum(port.P_acc[i] for port in ports))
            directivity = float(far.Dmax[index])
            if min(radiated, incident, accepted, directivity) <= 0 or not np.all(
                    np.isfinite([radiated, incident, accepted, directivity])):
                raise ValueError(f"invalid NF2FF power normalization at {self.frequency[i]:g} Hz")
            gain = 10 * log10(directivity * radiated / incident)
            summary.append({
                "frequency_hz": float(self.frequency[i]), "directivity_dbi": 10 * log10(directivity),
                "realized_gain_dbi": gain, "radiation_efficiency_percent": 100 * radiated / accepted,
                "radiated_w_at_1w_incident": radiated / incident,
                "net_accepted_w_at_1w_incident": accepted / incident,
            })
            field = far.E_norm[index]
            pattern = db(field / field.max()) + gain
            name = f"port_{drive_index + 1}_{self.frequency[i] / 1e9:.6f}GHz"
            np.savez_compressed(output / f"{name}_far_field.npz", theta_deg=theta, phi_deg=phi,
                                e_theta=far.E_theta[index], e_phi=far.E_phi[index],
                                realized_gain_dbi=pattern)
            fig, axes = plt.subplots(1, 2, subplot_kw={"projection": "polar"}, figsize=(9, 5),
                                     constrained_layout=True)
            floor = 5 * np.floor((gain - 35) / 5)
            ceiling = 5 * np.ceil(gain / 5)
            for axis, title, azimuth in zip(axes, ("E-plane (XZ)", "H-plane (YZ)"), (0, 90)):
                cut = np.r_[pattern[:, azimuth // step], pattern[-2::-1, (azimuth + 180) // step]]
                angle = np.deg2rad(np.r_[theta, 360 - theta[-2::-1]])
                axis.plot(angle, np.maximum(cut, floor))
                axis.set(rlim=(floor, ceiling), title=title)
                axis.set_theta_zero_location("N")
            fig.suptitle(f"Port {drive_index + 1} realized gain (dBi) at {self.frequency[i] / 1e9:.3f} GHz")
            fig.savefig(output / f"{name}_polar.png", dpi=220)
            plt.close(fig)

            # Use amplitude for the radial coordinate and absolute realized
            # gain for color so nulls remain at the origin.
            th, ph = np.meshgrid(np.deg2rad(theta), np.deg2rad(phi), indexing="ij")
            radius = field / field.max()
            norm = matplotlib.colors.Normalize(vmin=floor, vmax=ceiling)
            colors = matplotlib.colormaps["viridis"]
            fig = plt.figure(figsize=(7, 6), constrained_layout=True)
            axis = fig.add_subplot(projection="3d")
            axis.plot_surface(radius * np.sin(th) * np.cos(ph),
                              radius * np.sin(th) * np.sin(ph), radius * np.cos(th),
                              facecolors=colors(norm(pattern)), shade=False,
                              rstride=1, cstride=1, linewidth=0)
            axis.set(xlim=(-1, 1), ylim=(-1, 1), zlim=(-1, 1),
                     xlabel="X", ylabel="Y", zlabel="Z")
            axis.set_box_aspect((1, 1, 1))
            fig.colorbar(matplotlib.cm.ScalarMappable(norm=norm, cmap=colors), ax=axis,
                         shrink=0.65, label="Realized gain (dBi)")
            fig.savefig(output / f"{name}_far_field_3d.png", dpi=220)
            plt.close(fig)
        return summary

    def fields(self, path, options):
        from openEMS.utilities import HDF5Dump

        sheet_z = self.engine.topology.board_bounds()[1][2] * 1e-3
        stride = int(options.get("time_export_stride", 1))
        if stride < 1:
            raise ValueError("time_export_stride must be positive")
        for suffix in ("time", "frequency"):
            if not options.get(suffix, suffix == "frequency"):
                continue
            for name in ("E_substrate", "E_patch", "H_sheet"):
                with HDF5Dump(str(path / f"{name}_{suffix}.h5")) as dump:
                    mesh = dump.GetMesh()["lines"]
                    samples = dump.IterFD() if suffix == "frequency" else dump.IterTD()
                    for index, (sample, vector) in enumerate(samples):
                        if suffix == "time" and index % stride:
                            continue
                        if name == "H_sheet":
                            below = np.flatnonzero(mesh[2] < sheet_z - 1e-11)
                            above = np.flatnonzero(mesh[2] > sheet_z + 1e-11)
                            if not below.size or not above.size:
                                raise ValueError("surface current monitor must bracket the copper plane")
                            jump = vector[:, :, :, above[0]] - vector[:, :, :, below[-1]]
                            current = np.stack((-jump[1], jump[0], np.zeros_like(jump[0])))
                            _write_vtr(path / f"K_sheet_{suffix}_{index:06}.vtr",
                                       [*mesh[:2], np.array([sheet_z])],
                                       current[..., None], "K (A per m)", sample)
                        else:
                            _write_vtr(path / f"{name}_{suffix}_{index:06}.vtr", mesh,
                                       vector, "E (V per m)", sample)

    def process(self, result, output, estimates, target_hz=None):
        s = self.circuit(result, output)
        measured = db(s[0, 0])
        bands = match_bands(self.frequency, measured)
        resonance = int(np.argmin(measured))
        summary = {
            "resonance_mhz": float(self.frequency[resonance] / 1e6),
            "s11_min_db": float(measured[resonance]),
            "minimum_at_sweep_edge": resonance in (0, len(measured) - 1),
            "matched_bands": bands, "ports": [], "surrogate": {},
        }
        if target_hz is not None:
            i = int(np.searchsorted(self.frequency, target_hz))
            if i >= len(measured) or self.frequency[i] != target_hz:
                raise ValueError("target frequency is missing from the evaluated port spectrum")
            summary["target_freq_GHz"] = target_hz / 1e9
            summary["s11_at_target_dB"] = float(measured[i])
        plot_curves(output / "s11.png", self.frequency, measured, estimates)
        if estimates:
            write_csv(output / "s11_comparison.csv", (
                {"frequency_hz": frequency, "openems_db": measured[i],
                 **{f"prediction:{name}": value[i] for name, value in estimates.items()},
                 **{f"error:{name}": value[i] - measured[i] for name, value in estimates.items()}}
                for i, frequency in enumerate(self.frequency)))
        for name, values in estimates.items():
            minimum = int(np.argmin(values))
            summary["surrogate"][name] = {
                "resonance_error_mhz": float((self.frequency[minimum] - self.frequency[resonance]) / 1e6),
                "minimum_error_db": float(values[minimum] - measured[resonance]),
                "rmse_db": float(np.sqrt(np.mean((values - measured) ** 2))),
            }
        for driven, (path, ports, near_path, box) in enumerate(result):
            indices = resonance_indices(self.frequency, s[driven, driven],
                                        self.engine.options.get("resonance_bands_ghz"))
            report = {"port": driven + 1, **run_limit_status(path, self.engine.steps),
                      "resonances_hz": [float(self.frequency[i]) for i in indices],
                      "matched_bands": match_bands(self.frequency, db(s[driven, driven]))}
            if box is not None:
                report["nf2ff_run"] = run_limit_status(near_path, self.engine.steps)
                report["far_field"] = self.far_field(near_path, box, ports, driven, indices, output)
            summary["ports"].append(report)
        if self.engine.options.get("fields"):
            self.fields(result[0][0], self.engine.options["fields"])
        (output / "summary.json").write_text(
            json.dumps(summary, indent=2, allow_nan=False), encoding="utf-8")
        return summary
