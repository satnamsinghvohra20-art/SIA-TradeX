"""Produce a portable, compact study record from the four research CLI outputs."""
import argparse
import json
from pathlib import Path
from math import isclose

KEYS = ("trades", "wins", "net_pnl", "return_pct", "close_mark_drawdown_pct",
        "double_cost_return_pct", "extra_hour_delay_return_pct", "profit_factor",
        "fees", "slippage_estimate", "funding_paid", "positive_months", "resampled_5th_95th_pct")
SELECTED = "trend_7d_28d"


def rounded(obj):
    if isinstance(obj, dict):
        return {k: rounded(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [rounded(v) for v in obj]
    return round(obj, 8) if isinstance(obj, float) else obj


def snapshot(study, audit, extension, crosscheck):
    if (study["pretest_choice"] != SELECTED or extension["last_month"] != "2026-11"
            or extension["new_hours"] != 5136 or crosscheck["hours"] != 18984):
        raise ValueError("Expected the published research windows and pre-test choice")
    periods = {
        "btc_development": (study["periods"]["development"], None),
        "btc_validation": (study["periods"]["validation"], None),
        "btc_jan25_apr26": (study["periods"]["test"], audit),
    }
    for key, section in (("btc_may26_nov26", extension),
                         ("btc_jan25_nov26", extension["continuous_from_2025"]),
                         ("eth_jan25_apr26", crosscheck["original_to_april"]),
                         ("eth_may26_nov26", crosscheck["may_to_november"]),
                         ("eth_jan25_nov26", crosscheck["continuous_from_2025"])):
        periods[key] = section["metrics"], section["independent_check"]
    output = {
        "preselected": SELECTED, "starting_usdt": 1000,
        "primary_protocol_commit": "ff454dce17cf8598e33975e11dce64c761771f04",
        "source": study["source"], "mirrored_months_checked": crosscheck["btc_mirror_checks"],
        "sha256": {**study["sha256"], **extension["sha256"], **crosscheck["sha256"]},
        "periods": {},
    }
    for name, (metrics, check) in periods.items():
        ordered = sorted(metrics, key=lambda k: -metrics[k]["net_pnl"])
        rows = {k: {field: metrics[k][field] for field in KEYS} for k in ordered}
        section = {"ranking": rows, "preselected_monthly_pct": metrics[SELECTED]["monthly_pct"]}
        if check:
            if (not isclose(check["ending_balance"], metrics[SELECTED]["ending_balance"], rel_tol=0, abs_tol=1e-7)
                    or len(check["trades"]) != metrics[SELECTED]["trades"]):
                raise ValueError("Independent audit must agree with the selected rule")
            section["preselected_audit"] = {k:v for k,v in check.items() if k != "trades"}
            if name in ("btc_jan25_nov26", "eth_jan25_nov26"):
                section["preselected_audit"]["trades"] = check["trades"]
        output["periods"][name] = section
    return rounded(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for part in ("study", "audit", "extension", "crosscheck"):
        parser.add_argument(part, type=Path)
    args = parser.parse_args()
    files = [args.study, args.audit, args.extension, args.crosscheck]
    inputs = [json.loads(p.read_text(encoding="utf-8-sig")) for p in files]
    print(json.dumps(snapshot(*inputs), indent=2, allow_nan=False))
