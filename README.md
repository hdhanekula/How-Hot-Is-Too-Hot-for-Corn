# How Hot Is Too Hot for Corn?

**MSDS 696 Practicum II | Final analysis repository**

## Project question and decision
The motivating question is whether summer heat is associated with lower county-level corn yields in Iowa, Illinois, and Indiana (1980–2025). The intended decision-maker is a chief crop-insurance actuary. **Recommendation:** authorize further weather-risk analysis but do not change premiums based on the current yield-only evidence.

## What was actually completed
- Data profiling and cleaning of USDA NASS county corn-for-grain yields.
- Matched county comparison, 2011–2012, with a paired 95% confidence interval.
- State-by-state comparisons and 1980–2000 vs. 2001–2025 historical context.
- A previous-year yield forecast baseline evaluated on eligible 2021–2025 county-year records using mean absolute error (MAE).

**Not completed:** NOAA climate-data merge, heat threshold regression, climate-based model accuracy evaluation, and any actuarial premium calculation. There is no evidence here of heat causation.

## Key verified results

| Analysis | Result |
| --- | ---: |
| Original USDA rows | 13,012 |
| Rows excluded without county ANSI | 137 |
| Retained county-year records | 12,875 |
| Duplicate state–county–year keys | 0 |
| Matched counties with 2011 & 2012 yields | 265 |
| Mean yield 2011 / 2012 | 152.91 / 106.94 bu/acre |
| Mean decline, 2011–2012 | 45.97 bu/acre |
| 95% paired confidence interval for mean decline | 42.79–49.15 bu/acre |
| State mean declines | Illinois 58.2; Indiana 46.8; Iowa 34.4 bu/acre |
| Mean of yearly county-average yields: 1980–2000 / 2001–2025 | 119.12 / 171.15 bu/acre |
| Persistence holdout | 1,044 observations, 2021–2025 |
| Previous-year persistence MAE | 14.65 bu/acre |

## Repository guide

- `data/` — original supplied USDA CSV, renamed descriptively (data values unchanged).
- `scripts/analyze_corn_yields.py` — runnable script reproducing cleaned counts, paired analysis, historical context, state comparisons, benchmark, charts, and exported summaries.
- `notebooks/corn_yield_EDA_and_baseline.ipynb` — step-by-step Jupyter notebook explaining the methods.
- `outputs/` — generated CSV tables, JSON summary, and PNG charts.
- `slides/` — Week 8 presentation deck.
- `week2_original/` — original Week 2 profiling script from the previously prepared data package. That earlier script also contains NOAA download/join **capabilities**, but successful NOAA integration and weather results are **not claimed** for this final analysis.

**Provenance note:** The Jupyter notebook and `scripts/analyze_corn_yields.py` were assembled for the final submission to reproduce the verified USDA analyses. They should not be represented as weekly historical code commits or evidence that a weather model was fitted. The Week 2 script is preserved separately as an original project artifact.

## How to reproduce

Python 3.10+ is recommended. In a terminal from the repository root:

```bash
python -m pip install -r requirements.txt
python scripts/analyze_corn_yields.py
```

Compare `outputs/results_summary.json` with the table above. To run the interactive notebook, launch `jupyter notebook` and open `notebooks/corn_yield_EDA_and_baseline.ipynb`. The notebook works when launched from the root or from its folder. The analysis script reads the CSV through a path relative to the repository root, so it does not depend on personal machine paths.

## How the numbers were calculated

- **Data grain:** one state, county, and year per record. Exclude entries with no County ANSI; keep numeric USDA yield values, and check for duplicate keys.
- **Matched comparison:** calculate 2012 minus 2011 yield for every county observed in both years, then take the mean of those paired differences; use a paired *t* confidence interval (265 paired observations).
- **Historical comparison:** calculate the mean of reporting county yields each year, then average annual means separately for 1980–2000 and 2001–2025. This is *not* a claim that county coverage is fixed over time.
- **Forecasting benchmark:** for the 2021–2025 years, predict each county yield using the same county's yield in **the immediately preceding year**, require that year to exist, then calculate mean absolute error across 1,044 predictions.

## Limitations and ethical interpretation

This is an observational yield-only analysis. It cannot separate heat from drought, crop management, rainfall, or other conditions. County reporting availability can change over time. The paired 95% interval quantifies uncertainty for the mean paired change under standard assumptions; it does not establish a causal effect or say every county had that decline. The persistence MAE is only a baseline; it is not a weather model. No insurance premium adjustment is justified by these results alone.

## Data source

USDA National Agricultural Statistics Service (NASS), Quick Stats, corn for grain yield measured in bushels per acre, county-level SURVEY export, three states, 1980–2025. Source portal: https://quickstats.nass.usda.gov/ and bulk data information: https://www.nass.usda.gov/datasets/.
