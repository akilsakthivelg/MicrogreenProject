# GreenWaves hardware safety — deterministic, not AI-controlled

These are engineering guardrails, not horticultural recommendations.

- ESP32 continues local sensor acquisition and firmware safety limits.
- FastAPI is the only layer that may consider an AI recommendation for action.
- Muse output is untrusted input; validate every field.
- Never expose the Meta key to browser JS or ESP32 firmware.
- MQTT device/action names must be allowlisted.
- Require bounded durations; reject malformed, negative, missing or excessive values.
- Keep manual OFF and emergency shutdown paths.

## Actuator guardrails
- Pump: short pulse, cooldown, valid sensor checks and reservoir/drainage checks if available.
- Humidifier: bounded runs; keep mist away from sensor, camera and electronics.
- Peltier: verify heatsink performance, power, condensation and thermal limits; use a deadband and maximum runtime.
- Fans: minimum ON/OFF times; don't toggle rapidly.
- Grow light: timer-controlled photoperiod; safe startup/fault state.
- Project notes say relays are active-low (LOW=ON, HIGH=OFF); verify wiring before firmware changes.

## AI protocol
Return observations, hypotheses, recommendation, confidence and whether human check is needed. A structured response is not permission to execute an action. Start in advisory mode and require human approval. Backend must enforce hard-coded limits.
