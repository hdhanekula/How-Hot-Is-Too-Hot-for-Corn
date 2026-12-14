#!/usr/bin/env python3
"""MSDS 696 Week 2 data acquisition + profile builder.

Downloads and filters public USDA NASS Quick Stats bulk crops data, downloads
NOAA NCEI nClimDiv county monthly files, builds a verified five-state county
crosswalk, and writes a reproducible Week 2 data profile and trap-check report.

IMPORTANT: This script downloads ~1.05 GB of USDA compressed data plus NOAA
files. Run on a computer with a reliable internet connection and at least 3 GB
of free disk space. It preserves raw downloads and never overwrites them.
"""
from __future__ import annotations

import csv
import gzip
import html
import json
import math
import os
import re
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Iterable
from urllib.parse import urljoin

import pandas as pd
import requests

# ---- Project scope from the submitted Week 1 proposal ---------------------
STUDY_STATES = {"IA", "IL", "IN", "NE", "KS"}
NCDC_TO_STATE = {"11": "IL", "12": "IN", "13": "IA", "14": "KS", "25": "NE"}
STATE_TO_FIPS = {"IA": "19", "IL": "17", "IN": "18", "NE": "31", "KS": "20"}
START_YEAR, END_YEAR = 1980, 2025
MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
NASS_YIELD_DESC = "CORN, GRAIN - YIELD, MEASURED IN BU / ACRE"
NASS_ACRES_DESC = "CORN, GRAIN - ACRES HARVESTED"
NASS_KEEP_COLS = [
    "SOURCE_DESC", "SHORT_DESC", "AGG_LEVEL_DESC", "STATE_FIPS_CODE", "STATE_ALPHA",
    "COUNTY_CODE", "COUNTY_NAME", "ASD_CODE", "YEAR", "REFERENCE_PERIOD_DESC",
    "VALUE", "CV_%"
]

NASS_INDEX = "https://www.nass.usda.gov/datasets/"
NOAA_BASE = "https://www.ncei.noaa.gov/monitoring-content/data/us/climdiv/monthly/current/"
NOAA_PREFIXES = {
    "tmax": "climdiv-tmaxcy",
    "tavg": "climdiv-tmpccy",
    "pcpn": "climdiv-pcpncy",
}

ROOT = Path(__file__).resolve().parent
RAW = ROOT / "data" / "raw"
PROCESSED = ROOT / "data" / "processed"
REPORTS = ROOT / "data" / "reports"
for p in (RAW, PROCESSED, REPORTS):
    p.mkdir(parents=True, exist_ok=True)

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "MSDS696-Practicum-II-Student-Research/1.0 (public-data-download)"})


def now_local() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z")


def get_text(url: str, timeout=(30, 120)) -> str:
    r = SESSION.get(url, timeout=timeout)
    r.raise_for_status()
    return r.content.decode("utf-8", errors="replace")


def download(url: str, destination: Path, timeout=(30, 180)) -> None:
    """Download to .part then atomically rename; reuse completed downloads."""
    if destination.exists() and destination.stat().st_size > 0:
        print(f"[reuse] {destination.name}: {destination.stat().st_size:,} bytes already present")
        return
    temp = destination.with_suffix(destination.suffix + ".part")
    if temp.exists():
        temp.unlink()
    print(f"[download] {url}")
    start = time.time()
    bytes_done = 0
    last_report = 0
    try:
        with SESSION.get(url, stream=True, timeout=timeout) as r:
            r.raise_for_status()
            total = int(r.headers.get("Content-Length", "0") or 0)
            with open(temp, "wb") as f:
                for chunk in r.iter_content(chunk_size=8 * 1024 * 1024):
                    if not chunk:
                        continue
                    f.write(chunk)
                    bytes_done += len(chunk)
                    if bytes_done - last_report >= 64 * 1024 * 1024:
                        elapsed = max(time.time() - start, 0.1)
                        if total:
                            print(f"  {bytes_done/1e9:.2f}/{total/1e9:.2f} GB ({bytes_done/total:.0%}), {bytes_done/elapsed/1e6:.1f} MB/s")
                        else:
                            print(f"  {bytes_done/1e6:.0f} MB received, {bytes_done/elapsed/1e6:.1f} MB/s")
                        last_report = bytes_done
        if bytes_done == 0:
            raise RuntimeError(f"Empty download from {url}")
        temp.replace(destination)
        print(f"[saved] {destination} ({bytes_done:,} bytes)")
    except Exception:
        if temp.exists():
            temp.unlink()
        raise


def latest_nass_file() -> tuple[str, str]:
    page = get_text(NASS_INDEX)
    names = sorted(set(re.findall(r"qs\.crops_\d{8}\.txt\.gz", page)))
    if not names:
        raise RuntimeError("Could not find a qs.crops_YYYYMMDD.txt.gz link on the USDA NASS datasets page.")
    name = names[-1]
    return name, urljoin(NASS_INDEX, name)


def latest_noaa_file(prefix: str) -> tuple[str, str]:
    page = get_text(NOAA_BASE)
    names = sorted(set(re.findall(re.escape(prefix) + r"-v[\d.]+-\d{8}", page)))
    if not names:
        raise RuntimeError(f"Could not find the newest NOAA file for {prefix} at {NOAA_BASE}")
    return names[-1], urljoin(NOAA_BASE, names[-1])


def parse_nass(gz_path: Path) -> Path:
    out = PROCESSED / "nass_corn_county_yield_all_us.csv"
    if out.exists():
        out.unlink()
    total_rows = kept = 0
    print("[parse] Streaming the USDA TSV inside the gzip file. This can take a while.")
    with gzip.open(gz_path, "rt", encoding="utf-8", errors="replace", newline="") as fin, open(out, "w", encoding="utf-8", newline="") as fout:
        reader = csv.DictReader(fin, delimiter="\t")
        missing_cols = [c for c in NASS_KEEP_COLS if c not in (reader.fieldnames or [])]
        if missing_cols:
            raise RuntimeError(f"Unexpected NASS schema; missing columns: {missing_cols}. Fields found: {reader.fieldnames}")
        writer = csv.DictWriter(fout, fieldnames=NASS_KEEP_COLS, extrasaction="ignore")
        writer.writeheader()
        for row in reader:
            total_rows += 1
            desc = (row.get("SHORT_DESC") or "").strip()
            if (
                desc == NASS_YIELD_DESC
                and (row.get("AGG_LEVEL_DESC") or "").strip() == "COUNTY"
                and (row.get("SOURCE_DESC") or "").strip() == "SURVEY"
                and (row.get("REFERENCE_PERIOD_DESC") or "").strip() == "YEAR"
            ):
                writer.writerow({k: (row.get(k) or "").strip() for k in NASS_KEEP_COLS})
                kept += 1
            if total_rows % 5_000_000 == 0:
                print(f"  scanned {total_rows:,} source rows; kept {kept:,} county-yield rows")
    print(f"[NASS] scanned {total_rows:,} source rows; kept {kept:,} county corn-yield rows")
    return out


def parse_noaa_fixed_width(txt_path: Path, tag: str) -> Path:
    out = PROCESSED / f"noaa_county_{tag}_all_us.csv"
    months_out = MONTHS
    columns = ["ncdc_state", "county_code", "element", "year"] + months_out
    records = 0
    with open(txt_path, "r", encoding="ascii", errors="replace") as fin, open(out, "w", encoding="utf-8", newline="") as fout:
        writer = csv.DictWriter(fout, fieldnames=columns)
        writer.writeheader()
        for line_no, line in enumerate(fin, start=1):
            line = line.rstrip("\r\n")
            if len(line) < 95:
                continue
            try:
                row = {
                    "ncdc_state": line[0:2].strip().zfill(2),
                    "county_code": line[2:5].strip().zfill(3),
                    "element": line[5:7].strip().zfill(2),
                    "year": int(line[7:11]),
                }
                for i, m in enumerate(months_out):
                    value = line[11 + 7*i:18 + 7*i].strip()
                    row[m] = value
                writer.writerow(row)
                records += 1
            except Exception as exc:
                raise RuntimeError(f"Could not parse NOAA line {line_no} in {txt_path.name}: {line[:110]!r}") from exc
    print(f"[NOAA {tag}] parsed {records:,} county-year records")
    return out


def make_profile(nass_path: Path, noaa_paths: dict[str, Path], source_meta: dict) -> None:
    nass = pd.read_csv(nass_path, dtype=str, keep_default_na=False, low_memory=False)
    nass["YEAR_NUM"] = pd.to_numeric(nass["YEAR"], errors="coerce")
    nass["yield_numeric"] = pd.to_numeric(nass["VALUE"].str.replace(",", "", regex=False), errors="coerce")
    nass["STATE_FIPS_CODE"] = nass["STATE_FIPS_CODE"].astype(str).str.zfill(2)
    nass["COUNTY_CODE"] = nass["COUNTY_CODE"].astype(str).str.zfill(3)
    nass["GEOID5"] = nass["STATE_FIPS_CODE"] + nass["COUNTY_CODE"]

    climate = None
    noaa_stats = {}
    climate_files = {}
    for tag, path in noaa_paths.items():
        df = pd.read_csv(path, dtype={"ncdc_state": str, "county_code": str, "element": str}, low_memory=False)
        df["ncdc_state"] = df["ncdc_state"].astype(str).str.zfill(2)
        df["county_code"] = df["county_code"].astype(str).str.zfill(3)
        df["year"] = pd.to_numeric(df["year"], errors="coerce")
        for m in MONTHS:
            df[m] = pd.to_numeric(df[m], errors="coerce")
        noaa_stats[tag] = df
        df5 = df[df["ncdc_state"].isin(NCDC_TO_STATE)].copy()
        keep = ["ncdc_state", "county_code", "year"] + MONTHS
        rename = {m: f"{tag}_{m.lower()}" for m in MONTHS}
        df5 = df5[keep].rename(columns=rename)
        # The parsed NOAA files preserve the published numeric sentinels. The
        # analysis/join copy converts both documented and observed sentinels to NA.
        for m in MONTHS:
            clean_col = f"{tag}_{m.lower()}"
            df5[clean_col] = pd.to_numeric(df5[clean_col], errors="coerce").mask(
                pd.to_numeric(df5[clean_col], errors="coerce").isin([-99.99, -99.90])
            )
        if climate is None:
            climate = df5
        else:
            climate = climate.merge(df5, on=["ncdc_state", "county_code", "year"], how="outer", validate="one_to_one")
        climate_files[tag] = df

    # Static, explicitly documented crosswalk from NOAA/NCDC alphabetical state
    # codes to the NASS two-digit FIPS codes used by the study.
    climate["state_alpha"] = climate["ncdc_state"].map(NCDC_TO_STATE)
    climate["state_fips"] = climate["state_alpha"].map(STATE_TO_FIPS)
    climate["county_geoid5"] = climate["state_fips"].astype(str) + climate["county_code"].astype(str)
    climate["year"] = pd.to_numeric(climate["year"], errors="coerce")
    climate_5 = climate[climate["state_alpha"].isin(STUDY_STATES) & climate["year"].between(START_YEAR, END_YEAR)].copy()

    # Restrict NASS to the proposal's five states and 1980-2025. County 998 is
    # identified and excluded from the climate join; its original rows stay in
    # the all-US filtered source file.
    nass5 = nass[nass["STATE_ALPHA"].isin(STUDY_STATES) & nass["YEAR_NUM"].between(START_YEAR, END_YEAR)].copy()
    county_998_rows = int((nass5["COUNTY_CODE"] == "998").sum())
    nass5 = nass5[nass5["COUNTY_CODE"] != "998"].copy()
    nass5["yield_bu_acre"] = nass5["yield_numeric"]
    nass5["year"] = nass5["YEAR_NUM"].astype("Int64")

    key = ["STATE_FIPS_CODE", "COUNTY_CODE", "year"]
    dup = int(nass5.duplicated(key, keep=False).sum())
    out_join = PROCESSED / "corn_heat_county_year_5states_1980_2025.csv"
    if dup == 0:
        merged = nass5.merge(
            climate_5,
            left_on=["STATE_FIPS_CODE", "COUNTY_CODE", "year"],
            right_on=["state_fips", "county_code", "year"],
            how="left",
            validate="one_to_one",
            indicator=True,
        )
    else:
        # Never hide a duplicate-key issue: preserve rows and report it.
        merged = nass5.merge(
            climate_5,
            left_on=["STATE_FIPS_CODE", "COUNTY_CODE", "year"],
            right_on=["state_fips", "county_code", "year"],
            how="left",
            indicator=True,
        )
    merged.to_csv(out_join, index=False)

    # Polk County, Iowa crosswalk validation (FIPS 19153 ↔ NCDC state 13/county 153).
    polk_nass = nass5[(nass5["GEOID5"] == "19153")]
    polk_noaa = climate_5[(climate_5["ncdc_state"] == "13") & (climate_5["county_code"] == "153")]
    polk_nass_years = set(polk_nass["year"].dropna().astype(int).tolist())
    polk_noaa_years = set(polk_noaa["year"].dropna().astype(int).tolist())
    polk_overlap = len(polk_nass_years & polk_noaa_years)

    # NOAA missing sentinels by file and month; preserve raw downloads and report both codes.
    sentinel_rows = []
    sentinel_study_rows = []
    for tag, df in noaa_stats.items():
        vals = df[MONTHS]
        for sentinel in (-99.99, -99.90):
            sentinel_rows.append({"dataset": tag, "sentinel": sentinel, "count": int((vals == sentinel).sum().sum())})
        study = df[df["ncdc_state"].isin(NCDC_TO_STATE) & df["year"].between(START_YEAR, END_YEAR)]
        for sentinel in (-99.99, -99.90):
            sentinel_study_rows.append({"dataset": tag, "sentinel": sentinel, "count": int((study[MONTHS] == sentinel).sum().sum())})

    # Report key fields, not a guessed row grain.
    def missing_pct(series: pd.Series) -> float:
        s = series.astype(str).str.strip()
        return round(float((s.eq("") | s.eq("nan") | s.eq("<NA>")).mean() * 100), 3)

    nass_non_numeric = int(nass["yield_numeric"].isna().sum())
    nass_marker_counts = nass["VALUE"].str.strip().value_counts().to_dict()
    year_min = int(nass["YEAR_NUM"].min()) if nass["YEAR_NUM"].notna().any() else None
    year_max = int(nass["YEAR_NUM"].max()) if nass["YEAR_NUM"].notna().any() else None

    state_year_counts = (
        nass5.groupby(["STATE_ALPHA", "year"])["GEOID5"].nunique().reset_index(name="counties_reporting")
        .sort_values(["STATE_ALPHA", "year"])
    )
    state_year_counts.to_csv(REPORTS / "nass_county_coverage_by_state_year.csv", index=False)

    # Missingness for key joined fields. NOAA sentinels are flagged separately.
    candidate_cols = [
        "yield_bu_acre", "tmax_jul", "tmax_aug", "tavg_jul", "tavg_aug", "pcpn_jul", "pcpn_aug"
    ]
    missing_rows = []
    for col in candidate_cols:
        if col in merged.columns:
            s = pd.to_numeric(merged[col], errors="coerce")
            missing_rows.append({"column": col, "missing_n": int(s.isna().sum()), "total_n": len(merged), "missing_pct": round(float(s.isna().mean()*100), 3)})
    pd.DataFrame(missing_rows).to_csv(REPORTS / "joined_key_missingness.csv", index=False)
    pd.DataFrame(sentinel_rows).to_csv(REPORTS / "noaa_missing_sentinel_counts.csv", index=False)
    pd.DataFrame(sentinel_study_rows).to_csv(REPORTS / "noaa_missing_sentinel_counts_study_period.csv", index=False)
    token_counts = nass["VALUE"].astype(str).str.strip().value_counts()
    token_df = token_counts[token_counts.index.to_series().str.contains(r"[^0-9,.\-]", regex=True, na=False)].rename_axis("raw_value_token").reset_index(name="count")
    token_df.to_csv(REPORTS / "nass_non_numeric_value_tokens.csv", index=False)

    # Profile card report: fact 3 (one row) is based on observed records.
    lines = []
    lines.append("# Week 2 Data Profile Card — How Hot Is Too Hot for Corn?")
    lines.append("")
    lines.append(f"**Profile generated:** {now_local()}")
    lines.append("**Study window:** 1980–2025. **Primary states:** IA, IL, IN. **Comparison states:** NE, KS.")
    lines.append("")
    lines.append("## 1. Source")
    lines.append(f"- USDA NASS Quick Stats crops bulk file: {source_meta['nass_name']} — {NASS_INDEX}")
    lines.append(f"- NOAA NCEI nClimDiv county monthly files: {', '.join(source_meta['noaa_names'].values())} — {NOAA_BASE}")
    lines.append("- Download date/time recorded by this script: " + source_meta["downloaded_at"])
    lines.append("")
    lines.append("## 2. Size")
    lines.append(f"- Filtered USDA county corn-yield file: **{len(nass):,} rows × {len(NASS_KEEP_COLS):,} source columns**.")
    for tag, df in noaa_stats.items():
        lines.append(f"- NOAA {tag.upper()}: **{len(df):,} rows × {len(df.columns):,} columns** (all counties/years in downloaded file).")
    lines.append(f"- Five-state analysis join: **{len(merged):,} rows × {len(merged.columns):,} columns**.")
    lines.append("")
    lines.append("## 3. One row is one…")
    lines.append("- USDA filtered file: one county-level annual corn-grain yield survey estimate (one row per county and year, subject to duplicate-key check).")
    lines.append("- Each NOAA file: one county-year record for one climate measure, with 12 monthly values.")
    lines.append(f"- USDA duplicate county-year records in the five-state 1980–2025 subset: **{dup:,} rows involved in duplicate keys**.")
    lines.append("")
    lines.append("## 4. Time range")
    lines.append(f"- USDA filtered yield records: **{year_min}–{year_max}**.")
    for tag, df in noaa_stats.items():
        lines.append(f"- NOAA {tag.upper()}: **{int(df['year'].min())}–{int(df['year'].max())}**.")
    lines.append("")
    lines.append("## 5. Key columns and missingness")
    lines.append("- USDA key fields and observed missing percentages:")
    nass_missing_rows = []
    for col in ["STATE_ALPHA", "STATE_FIPS_CODE", "COUNTY_CODE", "YEAR", "VALUE"]:
        blank = nass[col].astype(str).str.strip().eq("")
        nass_missing_rows.append({"column": col, "missing_n": int(blank.sum()), "total_n": len(nass), "missing_pct": round(float(blank.mean()*100), 3)})
    pd.DataFrame(nass_missing_rows).to_csv(REPORTS / "nass_key_missingness.csv", index=False)
    for rec in nass_missing_rows:
        lines.append(f"  - `{rec['column']}`: {rec['missing_pct']:.3f}% missing/blank ({rec['missing_n']:,}/{rec['total_n']:,}).")
    lines.append(f"- USDA nonnumeric/suppressed `VALUE` entries after numeric conversion: **{nass_non_numeric:,} of {len(nass):,} ({(nass_non_numeric/max(len(nass),1))*100:.3f}%)**.")
    lines.append("- Five core analysis columns and missingness in the joined 5-state county-year table:")
    for rec in missing_rows[:5]:
        lines.append(f"  - `{rec['column']}`: {rec['missing_pct']:.3f}% missing ({rec['missing_n']:,}/{rec['total_n']:,}).")
    lines.append("- NOAA missing sentinels `-99.99` and `-99.90` are counted separately in `noaa_missing_sentinel_counts.csv` and `noaa_missing_sentinel_counts_study_period.csv`; do not treat them as temperatures or precipitation.")
    lines.append("- NOAA sentinels are converted to missing values in the analysis join, while raw source extracts are preserved.")
    lines.append("")
    lines.append("## 6. What is compared / does it fit?")
    lines.append("- Outcome: USDA county corn-for-grain yield in bushels per acre.")
    lines.append("- Main predictors: NOAA county monthly maximum and average temperature for July and August; precipitation is retained as context/control information.")
    lines.append("- Comparison: within-county yield response to hotter July–August conditions, and whether heat sensitivity differs between 1980–2000 and 2001–2025.")
    lines.append("- NOAA state code crosswalk: NCDC 11→IL, 12→IN, 13→IA, 14→KS, 25→NE; mapped to NASS FIPS 17, 18, 19, 20, 31, respectively.")
    lines.append(f"- Crosswalk validation, Polk County IA (NASS FIPS 19153 ↔ NOAA 13/153): **{len(polk_nass):,} USDA rows, {len(polk_noaa):,} NOAA county-year rows, {polk_overlap} overlapping years**.")
    lines.append("")
    lines.append("## Data quality decisions to carry forward (preliminary)")
    lines.append(f"- County code 998 combined-county rows in the five-state period: **{county_998_rows:,}** — exclude from county-level climate joins; preserve and count in the source extract.")
    lines.append(f"- USDA values that do not convert to numeric yield: **{nass_non_numeric:,}** — keep raw markers such as `(D)`; do not treat them as zero.")
    lines.append("- NOAA `-99.99`/`-99.90` counts are in the two sentinel-count CSVs; recode these values to missing for analysis, preserving raw source files.")
    lines.append("- County reporting counts by state/year are in `nass_county_coverage_by_state_year.csv`; inspect declines and consider a balanced-panel sensitivity check in later weeks.")
    lines.append("- The state-code crosswalk is required. Never join NOAA NCDC state codes directly to NASS FIPS codes.")
    lines.append("")
    lines.append("## Files produced")
    for f in sorted(PROCESSED.glob("*.csv")):
        lines.append(f"- `{f.relative_to(ROOT)}` ({f.stat().st_size:,} bytes)")
    for f in sorted(REPORTS.glob("*.csv")):
        lines.append(f"- `{f.relative_to(ROOT)}` ({f.stat().st_size:,} bytes)")
    (REPORTS / "week2_data_profile_card.md").write_text("\n".join(lines), encoding="utf-8")

    # Machine-readable execution snapshot.
    summary = {
        "generated_at": now_local(),
        "source_meta": source_meta,
        "nass_rows": len(nass), "nass_columns": len(NASS_KEEP_COLS),
        "nass_year_min": year_min, "nass_year_max": year_max,
        "nass_nonnumeric_value_rows": nass_non_numeric,
        "nass_duplicate_key_rows_five_states_period": dup,
        "county_998_rows_five_states_period": county_998_rows,
        "polk_ia_nass_rows": len(polk_nass), "polk_ia_noaa_rows": len(polk_noaa),
        "polk_ia_overlapping_years": polk_overlap,
        "joined_rows": len(merged), "joined_columns": len(merged.columns),
    }
    (REPORTS / "week2_data_profile_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    # Talk outline to complete with the generated counts, avoiding fabricated claims.
    top_problem = "The state-code crosswalk is essential: NOAA's state identifiers are NCDC alphabetical codes, while NASS uses FIPS."
    missing_rows = pd.DataFrame(missing_rows)
    problem_text = top_problem + f" County 998 rows excluded from the county join: {county_998_rows:,}."
    talk = f"""# Two-minute data-owner talk — draft after running the data profile

Hello, USDA NASS and NOAA NCEI data teams. I am using your county-level corn-yield and climate records for my MSDS 696 project, *How Hot Is Too Hot for Corn?*

The USDA extract contains {len(nass):,} county corn-yield records from {year_min} through {year_max}. Each NASS row represents an annual county yield estimate. The NOAA county files contain monthly maximum temperature, average temperature, and precipitation records, with one row per county and year for each climate measure. I am focusing on Iowa, Illinois, and Indiana, with Nebraska and Kansas as a comparison, for 1980–2025.

The biggest joining issue is that NOAA uses NCDC alphabetical state codes, while NASS uses state FIPS codes. For example, Iowa is 13 in NOAA but 19 in NASS. I built an explicit crosswalk and checked Polk County, Iowa (19153 in NASS against NOAA state 13 and county 153). County code 998 represents combined counties and cannot be matched to one county's weather, so I excluded those records from the county-level join and counted them separately.

I am also treating NOAA's -99.99 and -99.90 values as missing, and USDA suppression entries such as (D) as unavailable rather than zero. I will preserve the original downloads, document these decisions, and compare the analysis with and without flagged records where appropriate.

My main question for the data owners is whether the county identifiers and missing-value conventions in these current files are being interpreted correctly, especially where the published readme and observed missing codes differ.
"""
    (REPORTS / "data_owner_talk_draft.md").write_text(talk, encoding="utf-8")
    print("[done] Reports written to", REPORTS)


def main() -> int:
    print("MSDS 696 Week 2 — corn data acquisition + profile")
    print("Started:", now_local())
    free = shutil.disk_usage(ROOT).free
    print(f"Free disk space: {free/1e9:.2f} GB")
    if free < 2_500_000_000:
        raise RuntimeError("At least 2.5 GB free space is recommended before downloading the ~1.05 GB NASS archive plus processed files.")

    nass_name, nass_url = latest_nass_file()
    nass_gz = RAW / nass_name
    download(nass_url, nass_gz)

    noaa_names, noaa_paths, noaa_urls = {}, {}, {}
    for tag, prefix in NOAA_PREFIXES.items():
        name, url = latest_noaa_file(prefix)
        noaa_names[tag] = name
        noaa_urls[tag] = url
        raw_path = RAW / name
        download(url, raw_path)
        noaa_paths[tag] = parse_noaa_fixed_width(raw_path, tag)

    # Keep provenance documentation next to the raw source files.
    readme_url = urljoin(NOAA_BASE, "county-readme.txt")
    try:
        r = SESSION.get(readme_url, timeout=(30, 120))
        r.raise_for_status()
        (RAW / "NOAA_county-readme.txt").write_bytes(r.content)
    except Exception as exc:
        print(f"[warning] Could not save NOAA county readme: {exc}")

    nass_csv = parse_nass(nass_gz)
    source_meta = {
        "nass_name": nass_name,
        "nass_url": nass_url,
        "noaa_names": noaa_names,
        "noaa_urls": noaa_urls,
        "noaa_base": NOAA_BASE,
        "downloaded_at": now_local(),
    }
    (REPORTS / "source_manifest.json").write_text(json.dumps(source_meta, indent=2), encoding="utf-8")
    make_profile(nass_csv, noaa_paths, source_meta)
    print("\nSUCCESS. Review data/reports/week2_data_profile_card.md before using any numbers in WorldClass.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nStopped by user. Completed raw downloads are preserved; .part downloads are removed.")
        raise SystemExit(130)
    except Exception as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        print("No data counts should be reported unless they appear in the generated report files.", file=sys.stderr)
        raise SystemExit(1)
