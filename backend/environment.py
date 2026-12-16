# Module-level docstring clarifying that environmental metrics are generic scenario estimates rather than hardware measurements.
"""Scenario estimates, not hardware measurements or model-specific factors."""
# Define the reference URL for the Epoch AI per-token energy estimate used as the baseline workload proxy.
ENERGY_SOURCE='https://epoch.ai/gradient-updates/how-much-energy-does-chatgpt-use'
# Define the reference URL for the IEA global electricity grid carbon-intensity figure.
GRID_SOURCE='https://www.iea.org/reports/electricity-2026/emissions'
# Define the reference URL describing the one-token-model methodology behind the proxy factors.
METHOD_SOURCE='https://antarctica.io/research/one-token-model'
# Epoch GPT-4o scenario: 2.4 Wh for 10,000 input + 500 output tokens.
# Normalise only as a generic illustrative workload proxy; does not model cache, hardware, PUE or region.
# Convert the 2.4 Wh per 10,500-token scenario into kWh per 1,000,000 tokens (`2.4 / 1000` kWh scaled by `1e6 / 10500`).
KWH_PER_MILLION=2.4/10500*1000
# Define the global average grid emissions factor in kg CO2 per kWh for converting energy estimates into CO2 equivalents.
KG_CO2_PER_KWH=.435 # IEA estimated 2025 global electricity generation CO2 intensity
# Define the human-readable disclosure text surfaced alongside estimated energy and carbon metrics in API/UI outputs.
BASIS='Illustrative GPT-4o workload energy proxy × 2025 global grid intensity; not model-specific, not measured, excludes embodied emissions and cache adjustments.'

# Why we need it: Dashboards show an illustrative energy (kWh) and carbon (kg CO2) estimate derived from aggregate token counts.
# What it does: Reads `input_tokens` and `output_tokens` from `row` and returns `(energy_kwh, co2_kg)`, or `(None, None)` if either token count is missing.
def proxy(row):
    # Extract input and output token counts from the usage row.
    a,b=row.get('input_tokens'),row.get('output_tokens')
    # Return `(None, None)` when either token count is absent so partial rows do not produce misleading estimates.
    if a is None or b is None:
        # Propagate missing token data as a pair of `None` values.
        return None,None
    # Scale total tokens `(a + b)` in millions by `KWH_PER_MILLION` to estimate electricity consumption in kWh.
    energy=(a+b)/1e6*KWH_PER_MILLION
    # Return estimated kWh paired with estimated kg CO2 using the global grid intensity constant.
    return energy,energy*KG_CO2_PER_KWH
