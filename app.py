#!/usr/bin/env python3
"""Streamlit web interface for the NEM12 Meter Data Aggregation Tool."""

import io
import os
import sys
import tempfile

import pandas as pd
import plotly.express as px
import streamlit as st

sys.path.insert(0, os.path.dirname(__file__))

from src.aggregator import MeterDataAggregator
from src.generic_interval_parser import GenericIntervalParser
from src.nem12_parser import NEM12Parser
from src.tou_config import PeriodDefinition, TimeRange, validate_no_overlaps, validate_full_coverage
from src.utils import (
    detect_csv_format,
    parse_time_string,
    validate_generic_csv_structure,
    validate_nem12_structure,
)

VALID_STATES = ["NSW", "VIC", "QLD", "SA", "WA", "TAS", "NT", "ACT"]
SLOTS = {"wd": "Weekdays", "we": "Weekends", "hol": "Public Holidays"}


# ── Session state helpers ──────────────────────────────────────────────────────

def _pk(pid: int, *parts) -> str:
    """Build a stable, namespaced session_state key for a period widget."""
    return f"p{pid}_" + "_".join(str(p) for p in parts)


def _init_session_state() -> None:
    defaults = {
        "uploaded_bytes": None,
        "uploaded_name": None,
        "period_ids": [],
        "next_pid": 0,
        "results": None,
    }
    for key, val in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = val


# ── Range mutations ────────────────────────────────────────────────────────────

def _add_range(pid: int, slot: str) -> None:
    rid = st.session_state[_pk(pid, "next_rid")]
    st.session_state[_pk(pid, "next_rid")] += 1
    st.session_state[_pk(pid, f"{slot}_range_ids")].append(rid)
    st.session_state[_pk(pid, slot, rid, "start")] = ""
    st.session_state[_pk(pid, slot, rid, "end")] = ""


def _remove_range(pid: int, slot: str, rid: int) -> None:
    rids = st.session_state[_pk(pid, f"{slot}_range_ids")]
    rids.remove(rid)
    for suffix in ("start", "end"):
        key = _pk(pid, slot, rid, suffix)
        if key in st.session_state:
            del st.session_state[key]


# ── Period mutations ───────────────────────────────────────────────────────────

def _add_period() -> None:
    pid = st.session_state["next_pid"]
    st.session_state["next_pid"] += 1
    st.session_state["period_ids"].append(pid)

    n = len(st.session_state["period_ids"])
    st.session_state[_pk(pid, "name")] = f"Period {n}"
    st.session_state[_pk(pid, "price")] = ""
    st.session_state[_pk(pid, "next_rid")] = 0
    for slot in SLOTS:
        st.session_state[_pk(pid, f"{slot}_range_ids")] = []
    st.session_state[_pk(pid, "we_same_as_wd")] = True
    st.session_state[_pk(pid, "hol_same_as_we")] = True

    # Weekday gets one default range; weekend/holiday start empty (no coverage)
    _add_range(pid, "wd")
    rid = st.session_state[_pk(pid, "wd_range_ids")][0]
    st.session_state[_pk(pid, "wd", rid, "start")] = "07:00"
    st.session_state[_pk(pid, "wd", rid, "end")] = "22:00"

    st.rerun()


def _remove_period(pid: int) -> None:
    st.session_state["period_ids"].remove(pid)
    prefix = f"p{pid}_"
    for k in [k for k in st.session_state if k.startswith(prefix)]:
        del st.session_state[k]
    st.rerun()


# ── Period card rendering ──────────────────────────────────────────────────────

def _render_range_row(pid: int, slot: str, rid: int) -> None:
    c1, c2, c3 = st.columns([3, 3, 1])
    with c1:
        st.text_input(
            "Start",
            key=_pk(pid, slot, rid, "start"),
            placeholder="e.g. 07:00",
            label_visibility="collapsed",
        )
    with c2:
        st.text_input(
            "End",
            key=_pk(pid, slot, rid, "end"),
            placeholder="e.g. 22:00",
            label_visibility="collapsed",
        )
    with c3:
        st.write("")
        if st.button("✕", key=_pk(pid, slot, rid, "rm"), help="Remove range"):
            _remove_range(pid, slot, rid)
            st.rerun()


def _render_slot_ranges(pid: int, slot: str, label: str) -> None:
    rids = st.session_state[_pk(pid, f"{slot}_range_ids")]
    if rids:
        c1, c2, _ = st.columns([3, 3, 1])
        c1.caption("Start")
        c2.caption("End")
        for rid in rids:
            _render_range_row(pid, slot, rid)
    else:
        st.caption(f"*No ranges — period does not apply on {label.lower()}*")
    if st.button(f"+ Add {label.lower()} range", key=_pk(pid, slot, "add")):
        _add_range(pid, slot)
        st.rerun()


def _render_period_card(pid: int) -> None:
    name = st.session_state.get(_pk(pid, "name"), f"Period {pid}")
    with st.expander(f"**{name}**", expanded=True):
        c_name, c_price = st.columns([3, 2])
        with c_name:
            st.text_input(
                "Period name",
                key=_pk(pid, "name"),
                placeholder="e.g. Peak",
            )
        with c_price:
            st.text_input(
                "Price $/kWh (optional)",
                key=_pk(pid, "price"),
                placeholder="e.g. 0.35",
                help="Leave blank to skip cost calculation",
            )

        # Weekday ranges (always visible)
        st.markdown("**Weekday time ranges** *(in local clock time)*")
        _render_slot_ranges(pid, "wd", "weekday")

        # Weekend ranges
        st.markdown("**Weekend time ranges**")
        st.checkbox(
            "Same as weekday",
            key=_pk(pid, "we_same_as_wd"),
            help="Uncheck to set custom ranges or leave empty (period won't apply on weekends)",
        )
        if not st.session_state[_pk(pid, "we_same_as_wd")]:
            _render_slot_ranges(pid, "we", "weekends")

        # Holiday ranges
        st.markdown("**Public holiday time ranges**")
        st.checkbox(
            "Same as weekend",
            key=_pk(pid, "hol_same_as_we"),
            help="Uncheck to set custom ranges or leave empty (period won't apply on public holidays)",
        )
        if not st.session_state[_pk(pid, "hol_same_as_we")]:
            _render_slot_ranges(pid, "hol", "public holidays")

        st.divider()
        if st.button(
            "🗑 Remove this period",
            key=_pk(pid, "remove"),
            type="secondary",
        ):
            _remove_period(pid)


def _render_tou_builder() -> None:
    if not st.session_state["period_ids"]:
        st.info(
            "No periods defined yet. Add at least one (e.g. Peak, Off-peak, Shoulder)."
        )
    for pid in st.session_state["period_ids"]:
        _render_period_card(pid)
    st.markdown("")
    if st.button("➕ Add Period", use_container_width=True):
        _add_period()


# ── Build PeriodDefinition objects from session state ─────────────────────────

def _parse_time_range_from_state(pid: int, slot: str, rid: int) -> tuple:
    """Returns (TimeRange, None) on success or (None, error_str) on failure."""
    start_str = st.session_state.get(_pk(pid, slot, rid, "start"), "").strip()
    end_str = st.session_state.get(_pk(pid, slot, rid, "end"), "").strip()
    if not start_str or not end_str:
        return None, f"Empty time range (start='{start_str}', end='{end_str}')"
    try:
        start = parse_time_string(start_str)
        end = parse_time_string(end_str)
        return TimeRange(start_time=start, end_time=end), None
    except ValueError as e:
        return None, str(e)


def _build_periods() -> tuple:
    """Returns (list[PeriodDefinition], list[str errors])."""
    definitions = []
    errors = []

    for pid in st.session_state["period_ids"]:
        name = st.session_state.get(_pk(pid, "name"), "").strip() or f"Period {pid}"

        def _ranges_for_slot(slot):
            ranges = []
            for rid in st.session_state.get(_pk(pid, f"{slot}_range_ids"), []):
                start_str = st.session_state.get(_pk(pid, slot, rid, "start"), "").strip()
                end_str = st.session_state.get(_pk(pid, slot, rid, "end"), "").strip()
                if not start_str and not end_str:
                    continue  # blank row — silently skip
                if not start_str or not end_str:
                    errors.append(
                        f"Period '{name}' {SLOTS[slot]}: fill both start and end "
                        f"(start='{start_str}', end='{end_str}')"
                    )
                    continue
                tr, err = _parse_time_range_from_state(pid, slot, rid)
                if tr:
                    ranges.append(tr)
                else:
                    errors.append(f"Period '{name}' {SLOTS[slot]}: {err}")
            return ranges  # empty list = period doesn't apply on this day type

        wd_ranges = _ranges_for_slot("wd")
        if not wd_ranges:
            errors.append(f"Period '{name}': at least one weekday time range is required")

        we_same = st.session_state.get(_pk(pid, "we_same_as_wd"), True)
        we_ranges = list(wd_ranges) if we_same else _ranges_for_slot("we")

        hol_same = st.session_state.get(_pk(pid, "hol_same_as_we"), True)
        hol_ranges = list(we_ranges) if hol_same else _ranges_for_slot("hol")

        price_str = st.session_state.get(_pk(pid, "price"), "").strip()
        price = None
        if price_str:
            try:
                price = float(price_str)
                if price < 0:
                    errors.append(f"Period '{name}': price must be positive")
                    price = None
            except ValueError:
                errors.append(f"Period '{name}': invalid price '{price_str}'")

        p = PeriodDefinition(
            name=name,
            weekday_ranges=wd_ranges,
            weekend_ranges=we_ranges,
            holiday_ranges=hol_ranges,
            price_per_kwh=price,
        )
        definitions.append(p)

    return definitions, errors


# ── File upload handling ───────────────────────────────────────────────────────

def _handle_upload(uploaded) -> None:
    st.session_state["uploaded_bytes"] = uploaded.read()
    st.session_state["uploaded_name"] = uploaded.name
    st.session_state["results"] = None


# ── Aggregation pipeline ───────────────────────────────────────────────────────

def _run_aggregation(state: str) -> None:
    periods, errors = _build_periods()
    if errors:
        for e in errors:
            st.error(e)
        return

    if not periods:
        st.error("No valid periods defined.")
        return

    # Check for overlapping periods and warn
    overlap_warnings = validate_no_overlaps(periods)
    if overlap_warnings:
        st.warning("⚠ Overlapping time ranges detected:")
        for warning in overlap_warnings:
            st.warning(f"  • {warning}")
        st.info("When times overlap, the first matching period is used.")

    # Check for coverage gaps
    coverage_warnings = validate_full_coverage(periods)
    if coverage_warnings:
        st.warning("⚠ Incomplete 24-hour coverage:")
        for warning in coverage_warnings:
            st.warning(f"  • {warning}")
        st.info("Define periods to cover all 24 hours to avoid unclassified intervals.")

    with tempfile.NamedTemporaryFile(mode="wb", suffix=".csv", delete=False) as f:
        f.write(st.session_state["uploaded_bytes"])
        tmp = f.name

    try:
        fmt = detect_csv_format(tmp)
        if fmt == "unknown":
            st.error(
                "Unrecognised file format. Expected NEM12 (starts with '100,...') "
                "or generic interval CSV."
            )
            return

        if fmt == "nem12":
            ok, msg = validate_nem12_structure(tmp)
        else:
            ok, msg = validate_generic_csv_structure(tmp)

        if not ok:
            st.error(f"File validation failed: {msg}")
            return

        Parser = NEM12Parser if fmt == "nem12" else GenericIntervalParser
        parser = Parser(tmp, state)
        df = parser.parse()
        meter_info = parser.get_meter_info()

        aggregator = MeterDataAggregator(df, periods, state)
        detail_df = aggregator.classify_intervals()
        agg_df = aggregator.aggregate()
        stats = aggregator.get_summary_stats()

        st.session_state["results"] = {
            "agg_df": agg_df,
            "detail_df": detail_df,
            "stats": stats,
            "meter_info": meter_info,
        }

    except Exception as e:
        import traceback
        st.error(f"Aggregation failed: {e}")
        with st.expander("Traceback"):
            st.code(traceback.format_exc())
    finally:
        os.unlink(tmp)


# ── In-memory CSV generation ───────────────────────────────────────────────────

def _generate_agg_csv(agg_df: pd.DataFrame) -> str:
    df = agg_df.copy()
    has_cost = df["total_cost"].notna().any()

    rename = {
        "period": "Period",
        "total_kwh": "Total_kWh",
        "interval_count": "Interval_Count",
        "avg_kwh_per_interval": "Avg_kWh_per_Interval",
        "percentage": "Percentage_of_Total",
    }
    if has_cost:
        rename["total_cost"] = "Total_Cost"

    cols = [c for c in rename if c in df.columns]
    df = df[cols].rename(columns=rename)
    df["Total_kWh"] = df["Total_kWh"].round(2)
    df["Avg_kWh_per_Interval"] = df["Avg_kWh_per_Interval"].round(4)
    df["Percentage_of_Total"] = df["Percentage_of_Total"].round(2)
    if has_cost:
        df["Total_Cost"] = df["Total_Cost"].round(2)

    buf = io.StringIO()
    df.to_csv(buf, index=False)
    return buf.getvalue()


def _generate_detail_csv(detail_df: pd.DataFrame) -> str:
    df = detail_df.copy()
    df["timestamp"] = df["timestamp"].dt.strftime("%Y-%m-%d %H:%M:%S %Z")
    df = df[
        ["timestamp", "consumption_kwh", "period", "day_type", "quality_method", "is_estimate"]
    ].rename(
        columns={
            "timestamp": "Timestamp (Industry Time)",
            "consumption_kwh": "Consumption_kWh",
            "period": "Period",
            "day_type": "Day_Type",
            "quality_method": "Quality_Method",
            "is_estimate": "Is_Estimate",
        }
    )
    buf = io.StringIO()
    df.to_csv(buf, index=False)
    return buf.getvalue()


# ── Results rendering ──────────────────────────────────────────────────────────

def _render_metrics_row(meter_info: dict, stats: dict) -> None:
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("NMI", meter_info["nmi"])
    c2.metric("Total kWh", f"{stats['total_kwh']:,.2f}")
    d_start = stats["date_range_start"].strftime("%d %b %Y")
    d_end = stats["date_range_end"].strftime("%d %b %Y")
    c3.metric("Date Range", f"{d_start} – {d_end}")
    c4.metric("Total Days", stats["total_days"])
    c5.metric("Intervals", f"{stats['total_intervals']:,}")


def _render_warnings(stats: dict) -> None:
    for trans in stats.get("dst_transitions", []):
        t_type = (
            "Spring forward (lost hour)"
            if trans["transition_type"] == "spring_forward"
            else "Fall back (gained hour)"
        )
        st.info(
            f"DST transition on {trans['date']}: "
            f"{trans['interval_count']} intervals (expected {trans['expected_count']}) — {t_type}"
        )
    if stats.get("estimated_percentage", 0) > 0:
        st.warning(f"{stats['estimated_percentage']:.1f}% of data is estimated.")
    if stats.get("unclassified_percentage", 0) > 0:
        st.warning(
            f"{stats['unclassified_percentage']:.1f}% of intervals are unclassified. "
            "Check that your period time ranges cover all 24 hours."
        )


def _render_charts(agg_df: pd.DataFrame) -> None:
    c1, c2 = st.columns(2)
    with c1:
        fig = px.bar(
            agg_df,
            x="period",
            y="total_kwh",
            color="period",
            labels={"total_kwh": "Total kWh", "period": "Period"},
            title="Consumption by Period (kWh)",
            text_auto=".1f",
        )
        fig.update_layout(showlegend=False, margin=dict(t=40, b=10))
        st.plotly_chart(fig, use_container_width=True)
    with c2:
        fig2 = px.pie(
            agg_df,
            names="period",
            values="percentage",
            title="Consumption Distribution (%)",
            color_discrete_sequence=px.colors.qualitative.Set2,
        )
        fig2.update_layout(margin=dict(t=40, b=10))
        st.plotly_chart(fig2, use_container_width=True)


def _render_summary_table(agg_df: pd.DataFrame) -> None:
    st.subheader("Period Summary")
    df = agg_df.copy()
    has_cost = df["total_cost"].notna().any()

    df["total_kwh"] = df["total_kwh"].round(2)
    df["avg_kwh_per_interval"] = df["avg_kwh_per_interval"].round(4)
    df["percentage"] = df["percentage"].apply(lambda x: f"{x:.1f}%")

    rename = {
        "period": "Period",
        "total_kwh": "Total kWh",
        "interval_count": "Intervals",
        "avg_kwh_per_interval": "Avg kWh/Int",
        "percentage": "% of Total",
    }
    if has_cost:
        df["total_cost"] = df["total_cost"].apply(
            lambda x: f"${x:.2f}" if pd.notna(x) else "—"
        )
        rename["total_cost"] = "Total Cost"
    else:
        df = df.drop(columns=["total_cost"], errors="ignore")

    display_cols = [c for c in rename if c in df.columns]
    df = df[display_cols].rename(columns=rename)
    st.dataframe(df, use_container_width=True, hide_index=True)


def _render_day_type_table(stats: dict) -> None:
    total = stats["total_intervals"] or 1
    rows = {
        "Day Type": ["Weekday", "Weekend", "Public Holiday"],
        "Intervals": [
            stats["weekday_intervals"],
            stats["weekend_intervals"],
            stats["holiday_intervals"],
        ],
        "% of Total": [
            f"{stats['weekday_intervals'] / total * 100:.1f}%",
            f"{stats['weekend_intervals'] / total * 100:.1f}%",
            f"{stats['holiday_intervals'] / total * 100:.1f}%",
        ],
    }
    st.subheader("Day Type Breakdown")
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)


def _render_download_buttons(agg_df: pd.DataFrame, detail_df: pd.DataFrame, meter_info: dict) -> None:
    nmi = meter_info.get("nmi", "unknown")
    st.subheader("Download Results")
    c1, c2 = st.columns(2)
    with c1:
        st.download_button(
            label="⬇ Aggregated Results CSV",
            data=_generate_agg_csv(agg_df),
            file_name=f"aggregated_{nmi}.csv",
            mime="text/csv",
            use_container_width=True,
        )
    with c2:
        st.download_button(
            label="⬇ Detailed Intervals CSV",
            data=_generate_detail_csv(detail_df),
            file_name=f"detailed_{nmi}.csv",
            mime="text/csv",
            use_container_width=True,
        )


def _render_results() -> None:
    res = st.session_state["results"]
    if not res:
        return

    agg_df = res["agg_df"]
    detail_df = res["detail_df"]
    stats = res["stats"]
    meter_info = res["meter_info"]

    st.divider()
    st.header("Results")

    _render_metrics_row(meter_info, stats)
    _render_warnings(stats)

    if meter_info.get("all_nmis") and len(meter_info["all_nmis"]) > 1:
        st.warning(
            f"Multiple NMIs detected: {', '.join(meter_info['all_nmis'])}. "
            "Only the first NMI was processed."
        )

    chart_df = agg_df[agg_df["period"] != "Unclassified"].copy()
    _render_charts(chart_df)
    _render_summary_table(agg_df)
    _render_day_type_table(stats)
    _render_download_buttons(agg_df, detail_df, meter_info)


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    st.set_page_config(
        page_title="NEM12 Meter Data Aggregation Tool",
        page_icon="⚡",
        layout="wide",
    )
    _init_session_state()

    st.title("⚡ NEM12 Meter Data Aggregation Tool")
    st.caption(
        "Aggregate Australian electricity interval data (NEM12 or generic CSV) "
        "into custom Time-of-Use periods."
    )

    # ── Sidebar: state selector ────────────────────────────────────────────────
    with st.sidebar:
        st.header("Settings")
        state = st.selectbox(
            "Australian State",
            options=VALID_STATES,
            key="selected_state",
            help="Required for accurate timezone and public holiday handling.",
        )
        st.info(
            f"Meter data is stored in **Industry Time** (UTC+10). "
            f"TOU periods are matched against **{state}** local time."
        )
        st.markdown("---")
        st.markdown(
            "**Time format:** `HH:MM` (24-hour)  \n"
            "Overnight ranges supported, e.g. `22:00` → `07:00`"
        )

    # ── Section 1: Upload ─────────────────────────────────────────────────────
    st.header("1. Upload Meter Data")
    uploaded = st.file_uploader(
        "Upload NEM12 or generic interval CSV",
        type=["csv"],
        help="NEM12 files start with '100,...'. Generic files need columns: "
             "interval_start_at, interval_length, meterpoint_id/device_id, reading*_value.",
    )
    if uploaded is not None:
        if st.session_state["uploaded_name"] != uploaded.name or st.session_state["uploaded_bytes"] is None:
            _handle_upload(uploaded)

    if st.session_state["uploaded_name"]:
        st.success(f"Loaded: **{st.session_state['uploaded_name']}**")

    # ── Section 2: TOU periods ────────────────────────────────────────────────
    st.header("2. Define Time-of-Use Periods")
    st.caption(
        "Add one or more periods (e.g. Peak, Shoulder, Off-peak). "
        "Each period needs at least one weekday time range. "
        "Ensure all 24 hours are covered to avoid unclassified intervals."
    )
    _render_tou_builder()

    # ── Section 3: Run ────────────────────────────────────────────────────────
    st.header("3. Run Aggregation")
    has_file = st.session_state["uploaded_bytes"] is not None
    has_periods = len(st.session_state["period_ids"]) > 0
    can_run = has_file and has_periods

    if not has_file:
        st.caption("Upload a meter data file above to get started.")
    elif not has_periods:
        st.caption("Add at least one TOU period above.")

    if st.button("▶ Run Aggregation", type="primary", disabled=not can_run):
        with st.spinner("Parsing and aggregating…"):
            _run_aggregation(state)

    _render_results()


if __name__ == "__main__":
    main()
