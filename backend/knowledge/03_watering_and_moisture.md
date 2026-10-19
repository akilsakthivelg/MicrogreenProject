# Watering and moisture

Keep growing media adequately moist during germination and early growth while avoiding persistent waterlogging. Frequency depends on tray, substrate, seed density, evaporation, airflow and plant stage. General advice to check trays and water as needed is not a validated universal schedule.

## Moisture sensor calibration
A raw ADC reading is not a universal moisture percentage. It depends on sensor type, supply, insertion depth, substrate, salinity, temperature and ageing.

1. Record raw values in air/dry conditions.
2. Record values in the actual substrate at a defined moisture state.
3. Water thoroughly and allow drainage; record after drainage.
4. Repeat and document ranges/direction.
5. Use conservative ON/OFF thresholds with hysteresis.
6. Measure pump flow per second and verify drainage.

## Pump guardrails
- Never allow indefinite pump runtime from AI output.
- Enforce a hard maximum duration in firmware/backend.
- Use short pulses, then wait for distribution/drainage before re-reading.
- Add a cooldown between activations.
- Stop on missing/implausible/stuck sensor data; check reservoir if level sensing exists.
- Keep an independent emergency OFF path.

The model must not treat an arbitrary value like `45` as 45% moisture unless calibration supports that meaning.
