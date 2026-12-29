"""Re-evaluate a 50 ohm single-port patch sweep from openEMS time traces."""
import argparse
from pathlib import Path

import numpy as np
from openEMS.ports import UI_data


def minimum(directory):
    freq = np.arange(18000, 28001) * 1e5
    voltage, current = [
        UI_data([name], str(directory / "port_1"), freq, "pulse").ui_f_val[0]
        for name in ("port_ut_1", "port_it_1")
    ]
    incident = voltage + 50 * current
    if not np.all(np.isfinite(incident)) or np.min(abs(incident)) <= 1e-10 * np.max(abs(incident)):
        raise ValueError(f"{directory}: inadequate incident signal")
    db = 20 * np.log10(abs((voltage - 50 * current) / incident))
    index = np.argmin(db)
    return freq[index] / 1e6, db[index]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directories", type=Path, nargs="+")
    for path in parser.parse_args().directories:
        mhz, db = minimum(path)
        print(f"{path}: {mhz:.1f} MHz, {db:.4f} dB")
