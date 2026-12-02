"""Compare S11 at one common frequency per case, using pairwise denominators."""

import json
from math import isfinite
from statistics import fmean


INPUT_FIELDS = {
    "target_freq_GHz": "target_freq_GHz",
    "initial_s11_dB": "initial_s11_dB",
    "cst_s11_dB": "CST_s11_dB",
    "ml_s11_dB": "ML_s11_dB",
}
RESULT_FIELDS = ("openEMS_s11_dB", "diff_vs_CST_dB", "diff_vs_ML_dB",
                 "openEMS_pass", "spec_agree_with_CST")
TABLE_FIELDS = ("case_id", "status", *INPUT_FIELDS.values(), *RESULT_FIELDS)


def optional_number(value, field):
    if value is None or value == "":
        return None
    number = float(value)
    if isinstance(value, bool) or not isfinite(number):
        raise ValueError(f"{field} must be a finite number")
    return number


def compare(row, measured):
    passed = measured <= -10
    cst, ml = row["CST_s11_dB"], row["ML_s11_dB"]
    return {
        "openEMS_s11_dB": measured,
        "diff_vs_CST_dB": None if cst is None else abs(measured - cst),
        "diff_vs_ML_dB": None if ml is None else abs(measured - ml),
        "openEMS_pass": passed,
        "spec_agree_with_CST": None if cst is None else passed == (cst <= -10),
    }


def summarize(rows):
    ok = [r for r in rows if r["status"] == "ok"]
    cst = [r for r in ok if r["CST_s11_dB"] is not None]
    ml = [r for r in ok if r["ML_s11_dB"] is not None]
    return {
        "total_cases": len(rows), "ok_cases": len(ok),
        "cst_pairs": len(cst), "ml_pairs": len(ml),
        "openEMS_pass_rate_pct": 100 * fmean(r["openEMS_pass"] for r in ok) if ok else None,
        "spec_agreement_with_CST_pct": 100 * fmean(r["spec_agree_with_CST"] for r in cst) if cst else None,
        "mae_vs_CST_dB": fmean(r["diff_vs_CST_dB"] for r in cst) if cst else None,
        "bias_vs_CST_dB": fmean(r["openEMS_s11_dB"] - r["CST_s11_dB"] for r in cst) if cst else None,
        "mae_vs_ML_dB": fmean(r["diff_vs_ML_dB"] for r in ml) if ml else None,
        "reflection_power_mae_pct": 100 * fmean(
            abs(10 ** (r["openEMS_s11_dB"] / 10) - 10 ** (r["CST_s11_dB"] / 10))
            for r in cst) if cst else None,
    }


def _display(value):
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.4f}"
    return str(value)


def finish_report(rows, output):
    stats = summarize(rows)
    (output / "em_comparison_summary.json").write_text(
        json.dumps(stats, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print("\n逐案對照表")
    table = [list(TABLE_FIELDS)] + [[_display(r[k]) for k in TABLE_FIELDS] for r in rows]
    widths = [max(map(len, column)) for column in zip(*table)]
    for line in table:
        print("  ".join(value.rjust(width) for value, width in zip(line, widths)))
    print("\n跨求解器準確度總結成績單")
    print(f"有效案例 {stats['ok_cases']}/{len(rows)}，CST 配對 {stats['cst_pairs']}，ML 配對 {stats['ml_pairs']}")
    for label, key in (
        ("openEMS 達標率 (%)", "openEMS_pass_rate_pct"),
        ("CST 規格判定一致率 (%)", "spec_agreement_with_CST_pct"),
        ("openEMS vs CST MAE (dB)", "mae_vs_CST_dB"),
        ("openEMS − CST Bias (dB)", "bias_vs_CST_dB"),
        ("openEMS vs ML MAE (dB)", "mae_vs_ML_dB"),
        ("反射功率平均絕對誤差 (百分點)", "reflection_power_mae_pct"),
    ):
        print(f"  {label}  {_display(stats[key])}")
