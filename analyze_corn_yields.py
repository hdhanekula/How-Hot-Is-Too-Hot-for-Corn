"""Reproduce completed USDA corn-yield analyses for MSDS 696.

Usage from repository root:
    python scripts/analyze_corn_yields.py

This script was assembled for the final GitHub submission to reproduce the
verified methods/results. It is NOT evidence that code with this filename
was run during each earlier project week. No NOAA weather model is fitted.
"""

from pathlib import Path
import json
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "data" / "usda_corn_yield_IA_IL_IN_1980_2025.csv"
OUTPUT = ROOT / "outputs"
OUTPUT.mkdir(exist_ok=True)


def load_and_clean():
    raw = pd.read_csv(SOURCE, low_memory=False)
    assert len(raw) == 13012, f"Unexpected raw record count: {len(raw)}"
    assert set(raw["State"].unique()) == {"IOWA", "ILLINOIS", "INDIANA"}
    dropped = raw.loc[raw["County ANSI"].isna()].copy()
    cleaned = raw.loc[raw["County ANSI"].notna()].copy()
    cleaned["yield_bu_acre"] = pd.to_numeric(
        cleaned["Value"].astype(str).str.replace(",", "", regex=False),
        errors="coerce",
    )
    # Do not substitute zero for missing/suppressed yields.
    cleaned = cleaned.loc[cleaned["yield_bu_acre"].notna()].copy()
    keys = ["State ANSI", "County ANSI", "Year"]
    n_duplicates = int(cleaned.duplicated(keys).sum())
    if n_duplicates:
        raise ValueError(f"Expected unique county-year rows; found {n_duplicates} duplicates")
    assert len(cleaned) == 12875
    counts = {
        "raw_rows": int(len(raw)), "raw_columns": int(len(raw.columns)),
        "removed_rows_without_county_ansi": int(len(dropped)),
        "retained_county_year_rows": int(len(cleaned)),
        "duplicate_state_county_year_keys": n_duplicates,
        "first_year": int(cleaned["Year"].min()),
        "last_year": int(cleaned["Year"].max()),
    }
    return cleaned, counts


def matched_2011_2012(cleaned):
    wide = cleaned.pivot(index=["State", "State ANSI", "County ANSI"], columns="Year", values="yield_bu_acre")
    matched = wide[[2011, 2012]].dropna().copy()
    matched["change_2012_minus_2011"] = matched[2012] - matched[2011]
    n = len(matched)
    mean_change = float(matched["change_2012_minus_2011"].mean())
    sd = float(matched["change_2012_minus_2011"].std(ddof=1))
    # 95% paired t interval, requires scipy.
    from scipy.stats import t
    margin = float(t.ppf(0.975, df=n-1) * sd / np.sqrt(n))
    summary = {
        "matched_counties": n,
        "mean_2011_bu_acre": float(matched[2011].mean()),
        "mean_2012_bu_acre": float(matched[2012].mean()),
        "mean_change_2012_minus_2011": mean_change,
        "mean_decline_bu_acre": -mean_change,
        "decline_95pct_CI_lower": -mean_change - margin,
        "decline_95pct_CI_upper": -mean_change + margin,
        "two_sided_p_value": float(2*t.sf(abs(mean_change/(sd/np.sqrt(n))), df=n-1)),
    }
    state_summary = (matched.reset_index()
                     .groupby("State", as_index=False)
                     .agg(matched_counties=("change_2012_minus_2011", "size"),
                          mean_change_bu_acre=("change_2012_minus_2011", "mean")))
    matched.reset_index().to_csv(OUTPUT / "matched_counties_2011_2012.csv", index=False)
    state_summary.to_csv(OUTPUT / "state_declines_2011_2012.csv", index=False)
    return summary, state_summary


def historical_context(cleaned):
    # Equal weight to counties within each year, then equal weight to years.
    annual = cleaned.groupby("Year", as_index=False)["yield_bu_acre"].mean()
    early = annual.loc[annual["Year"].between(1980, 2000), "yield_bu_acre"].mean()
    late = annual.loc[annual["Year"].between(2001, 2025), "yield_bu_acre"].mean()
    annual.to_csv(OUTPUT / "annual_county_mean_yield.csv", index=False)
    return {"mean_of_annual_county_mean_1980_2000": float(early),
            "mean_of_annual_county_mean_2001_2025": float(late),
            "difference_bu_acre": float(late-early)}, annual


def persistence_baseline(cleaned):
    # A previous-year observation is valid only when it is exactly year-1.
    keys = ["State ANSI", "County ANSI"]
    panel = cleaned.sort_values(keys+["Year"]).copy()
    grouped = panel.groupby(keys)
    panel["previous_year"] = grouped["Year"].shift(1)
    panel["prediction_previous_year_bu_acre"] = grouped["yield_bu_acre"].shift(1)
    test = panel.loc[
        panel["Year"].between(2021, 2025)
        & (panel["previous_year"] == panel["Year"] - 1)
        & panel["prediction_previous_year_bu_acre"].notna()
    ].copy()
    test["absolute_error_bu_acre"] = (
        test["yield_bu_acre"]-test["prediction_previous_year_bu_acre"]
    ).abs()
    test[["State", "County", "Year", "yield_bu_acre",
          "prediction_previous_year_bu_acre", "absolute_error_bu_acre"]].to_csv(
              OUTPUT / "baseline_holdout_predictions_2021_2025.csv", index=False)
    yearly = test.groupby("Year", as_index=False).agg(
        test_observations=("absolute_error_bu_acre", "size"),
        mean_absolute_error_bu_acre=("absolute_error_bu_acre", "mean"))
    yearly.to_csv(OUTPUT / "baseline_mae_by_year.csv", index=False)
    return {"holdout_years": "2021–2025", "test_observations": int(len(test)),
            "overall_mae_bu_acre": float(test["absolute_error_bu_acre"].mean())}, yearly


def make_charts(paired, states, annual, yearly):
    plt.figure(figsize=(7, 4.5))
    plt.bar(["2011", "2012"], [paired["mean_2011_bu_acre"], paired["mean_2012_bu_acre"]])
    plt.ylim(bottom=0)
    plt.ylabel("Mean corn yield (bushels/acre)")
    plt.title("Same 265 counties: 2011 versus 2012")
    plt.tight_layout()
    plt.savefig(OUTPUT/"paired_2011_2012.png", dpi=170)
    plt.close()

    plt.figure(figsize=(7, 4.5))
    plt.bar(states["State"], -states["mean_change_bu_acre"])
    plt.ylim(bottom=0)
    plt.ylabel("Mean yield decline (bushels/acre)")
    plt.title("2011–2012 matched county declines by state")
    plt.tight_layout()
    plt.savefig(OUTPUT/"declines_by_state.png", dpi=170)
    plt.close()

    plt.figure(figsize=(8, 4.5))
    plt.plot(annual["Year"], annual["yield_bu_acre"])
    plt.ylabel("Average county yield (bushels/acre)")
    plt.xlabel("Year")
    plt.title("Annual mean county corn yield, 1980–2025")
    plt.tight_layout()
    plt.savefig(OUTPUT/"annual_yield_trend.png", dpi=170)
    plt.close()

    plt.figure(figsize=(7, 4.5))
    plt.bar(yearly["Year"].astype(str), yearly["mean_absolute_error_bu_acre"])
    plt.ylim(bottom=0)
    plt.ylabel("MAE (bushels/acre)")
    plt.title("Previous-year persistence forecast: 2021–2025")
    plt.tight_layout()
    plt.savefig(OUTPUT/"baseline_mae_by_year.png", dpi=170)
    plt.close()


def main():
    cleaned, profile = load_and_clean()
    paired, states = matched_2011_2012(cleaned)
    history, annual = historical_context(cleaned)
    baseline, yearly = persistence_baseline(cleaned)
    make_charts(paired, states, annual, yearly)
    result = {"data_profile": profile, "matched_county_analysis": paired,
              "historical_context": history, "persistence_baseline": baseline}
    (OUTPUT/"results_summary.json").write_text(json.dumps(result, indent=2))
    for title, values in result.items():
        print(f"\n{title}")
        print(json.dumps(values, indent=2))
    print("\nOutput tables and figures written to outputs/")

if __name__ == "__main__":
    main()
