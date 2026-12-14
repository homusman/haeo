# Native EV support for family charging

Adds an optional **maximum charge level** input to HAEO's native EV element. It can read unPlugged's Maximum SoC forecast, allowing the family requirement (minimum by departure) and the car's ceiling to remain separate. Omission preserves existing EV behaviour.

The optimiser uses raw forecasts and existing feasibility/acceptance policies. This release does not add a second optimiser or change stationary-battery dispatch. Modelled maximum SoC uses the existing battery charge-limit penalty mechanism; physical charger control enforces its own ceiling separately.

Use with unPlugged Forecast v0.2.18's bundled Family EV Charging card and HAEO Dispatch v0.2.17's opt-in EV controller. Map the household-only forecast when adding the EV as a separate topology element to avoid double counting.

See [the complete family charging setup and recovery guide](https://github.com/homusman/unPlugged-forecast/blob/main/docs/family-charging.md). Existing vanilla HAEO, actuator mappings and production settings are not modified automatically.

Validation: economic regression covers distinct minimum/maximum EV requirements, deadline availability and the omitted-maximum path. Release checks also run startup and frontend regression suites.
