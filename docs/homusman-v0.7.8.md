# HAEO Homusman v0.7.8

Adds optional **direct economic benefit time discounting at the acceptance gate**. Candidate optimisation still sees the original supplied forecasts. Retained-plan optimisation, grid tracking, correction budgets, physical feasibility checks and their penalties are unchanged.

In the hub’s Configure → Advanced section, enable **Discount future economic benefit at acceptance** and set:

- **Full-weight benefit window**: 1 hour by default. Economic differences inside this window keep their full value.
- **Benefit discount half-life**: 6 hours by default. After the window, the weight above the minimum halves each half-life.
- **Minimum economic benefit weight**: 0 by default. Use 1 for no attenuation.

The feature defaults off, preserving existing settings until you enable it. With the default curve, point weights are 100% through hour 1, 50% at hour 7 and 25% at hour 13. Both favourable and unfavourable economic differences receive the same time weight. Actual variable-length intervals use the integrated average weight, so changing interval resolution cannot alter constant-flow benefit. Transfer prices, battery cycling costs and policy/tag pricing are weighted. Terminal stored energy receives the horizon-end weight. SoC and unmet-demand penalties retain their full value.

Existing tariff-deviation weighting and spike suppression remain separate and compose with this option. They are also gate-only. The displayed benefit and gate costs use the final weighted score; diagnostics add `benefit_before_time_discount` for comparison, after existing tariff weighting but before this direct discount.

Smaller acceptance thresholds may now be useful because remote economic differences contribute less. Small near-term changes can still trigger replacements; minimum acceptance spacing remains available. No threshold is changed automatically. This is not a real-time control loop, and an infeasible retained plan can still require immediate replacement.

Update through HACS, restart Home Assistant Core, then enable and tune the new option. A fresh initial plan is generated after restart. No production changes are made by publishing this release. To roll back, reinstall v0.7.6 through HACS and restart Core.

This release also includes formatting and typing cleanup for the new scoring code and tests; its acceptance behaviour matches v0.7.7.
