"""Scenario estimates, not hardware measurements or model-specific factors."""
ENERGY_SOURCE='https://epoch.ai/gradient-updates/how-much-energy-does-chatgpt-use'
GRID_SOURCE='https://www.iea.org/reports/electricity-2026/emissions'
METHOD_SOURCE='https://antarctica.io/research/one-token-model'
# Epoch GPT-4o scenario: 2.4 Wh for 10,000 input + 500 output tokens.
# Normalise only as a generic illustrative workload proxy; does not model cache, hardware, PUE or region.
KWH_PER_MILLION=2.4/10500*1000
KG_CO2_PER_KWH=.435 # IEA estimated 2025 global electricity generation CO2 intensity
BASIS='Illustrative GPT-4o workload energy proxy × 2025 global grid intensity; not model-specific, not measured, excludes embodied emissions and cache adjustments.'

def proxy(row):
    a,b=row.get('input_tokens'),row.get('output_tokens')
    if a is None or b is None:return None,None
    energy=(a+b)/1e6*KWH_PER_MILLION
    return energy,energy*KG_CO2_PER_KWH
