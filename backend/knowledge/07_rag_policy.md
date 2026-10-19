# RAG and model policy

- Search by crop, growth stage, symptom and question; start with top_k=4.
- Keep source filename/title with each passage.
- If no relevant source is found, state that evidence is missing.
- Separate measured facts, visible observations, hypotheses and recommendations.
- Treat moisture as raw ADC unless calibration is provided.
- Do not diagnose pathogens or certify food safety from an RGB image.
- Ask for stage when it affects advice.
- Treat study-specific ranges as experimental, not universal.
- Prefer inspection over high-impact actions under uncertainty.
- Never bypass deterministic hardware safety limits.
- State when readings are missing, stale or implausible.
- RAG supplies context at request time; it does not train or permanently change Muse.

## Evaluation
Log timestamp, batch ID, sensor snapshot, retrieved source files, model output, approved/actual action and eventual harvest result. Evaluate outcomes before enabling automation.
