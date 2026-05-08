# NEM12 Meter Data Aggregation Tool

Aggregate Australian electricity interval meter data (NEM12 or CSV) into time-of-use periods with cost calculation.

## Quick Start

1. **Install dependencies:**
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate  # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   ```

2. **Place CSV files in `input/` directory**

3. **Run:**
   ```bash
   python meter_aggregator.py  # CLI
   streamlit run app.py        # Web UI
   ```

## Features

- **Dual interface**: Command-line or Streamlit web app
- **Format support**: NEM12 and generic interval CSV
- **Time-of-use periods**: Define custom periods for weekdays/weekends/holidays
- **Timezone handling**: Industry time (UTC+10) → state-specific local time
- **Public holidays**: Automatic detection by Australian state
- **Cost calculation**: Optional pricing per period
- **DST support**: Detects and handles daylight saving transitions

## How It Works

1. **Select file** from `input/` directory
2. **Choose state** (NSW, VIC, QLD, SA, WA, TAS, NT, ACT) for timezone conversion
3. **Define periods** with time ranges in local time (e.g., Peak 16:00-20:00)
4. **Optional**: Set price per kWh for each period
5. **Get results**: Console output + CSV exports in `output/`

## Timezone Handling

- **Input**: Meter data in Industry Time (UTC+10, no DST)
- **Classification**: Uses state-specific local time for TOU matching
- **Output**: Timestamps shown in Industry time, classification uses local time
- **Example**: NSW summer — Industry 16:00 = Local 17:00 (AEDT). Peak "16:00-20:00" matches local 4-8 PM.

## File Formats

### NEM12
Standard Australian format with records 100, 200, 300, 500, 900.

### Generic CSV
Wide-format with columns: `interval_start_at`, `interval_length`, `meterpoint_id`/`device_id`, `reading1_value`, etc.

## Output Files

Saved to `output/`:
- `aggregated_results_{NMI}_{timestamp}.csv` — totals by period
- `detailed_intervals_{NMI}_{timestamp}.csv` — interval-level data (optional)

## Project Structure

```
├── meter_aggregator.py          # CLI entry point
├── app.py                       # Streamlit web UI
├── run.sh / run.bat             # Helper scripts
├── src/
│   ├── nem12_parser.py          # NEM12 parser
│   ├── generic_interval_parser.py
│   ├── aggregator.py            # Classification & aggregation
│   ├── tou_config.py            # Period definitions
│   ├── output_formatter.py      # Results formatting
│   └── utils.py                 # Utilities
├── input/                       # Place CSV files here
├── output/                      # Results exported here
└── tests/                       # Test data
```

## Tips

- **Cover 24 hours**: Define periods for all hours to avoid unclassified intervals
- **Use local time**: Define ranges in your clock time (16:00 = 4 PM)
- **Midnight wrap**: Use `22:00-07:00` for overnight periods
- **No gaps**: End time of one period = start time of next (e.g., Peak ends 17:00, Off-peak starts 17:00)
- **DST**: Tool handles automatically — check warnings on transition days

## Troubleshooting

**No CSV files found**: Ensure files are in `input/` with `.csv` extension

**Invalid file format**: Verify NEM12 structure or CSV has required columns

**High unclassified intervals**: Check time ranges cover full 24 hours

**Import errors**: Run `pip install -r requirements.txt` in virtual environment

## Version

1.2.0 — State-specific timezone handling with DST transition detection
