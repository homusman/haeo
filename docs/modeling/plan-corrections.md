# Bounded corrections to accepted plans

The Homusman acceptance gate evaluates a retained schedule against a newly optimised candidate using the same current inputs. The retained schedule may adjust battery charge and discharge to remain feasible.

For each battery and interval, nonnegative variables bound the absolute deviation of each scheduled direction from its acceptance reference. Their sum is bounded by the configured correction power in kW. The duration-weighted sum over the retained horizon, plus correction energy already elapsed, is bounded by the lifetime budget in kWh. Charge and discharge deviations share this budget and cannot cancel.

The reference survives each continuation. An appended tail establishes its reference when first added. Elapsed corrections are charged to the budget before trimming the old horizon, preventing repeated extensions from replenishing it.

The retained solve first minimises configured SoC target penalties within its correction limits. It next minimises the duration-weighted absolute error from each accepted net grid power reference (import positive), before minimising total absolute correction energy while preserving that penalty minimum. Among equally effective corrections of the same size, it favours later intervals using a correction-energy weight of 1 / (1 + hours from the current horizon start). Each minimum is bounded within a small numerical tolerance before the next stage. The final stage performs the ordinary economic solve with its usual tie breaker.

The economic gate compares that corrected retained schedule with the candidate. A near-term correction remains available when it is necessary to reduce a SoC violation or satisfy a physical constraint. Model power balance and physical limits remain enforced throughout.

Configured operational SoC targets retain the model's existing penalty behavior. The correction mechanism changes held action constraints and uses a disposable network with physical relaxation disabled.

History preserves the original acceptance snapshot. Corrections receive revision numbers and compact changed-interval records. Elapsed portions of published output schedules are stored separately for the historical graph. These scheduled traces are distinct from Recorder measurements of actual hardware behavior.


Grid references are captured from bidirectional external nodes and remain anchored through revisions, like battery references. They are tracking objectives, not equality constraints, and do not consume battery correction budgets. Intentional imports and exports are preserved as targets. If updated SoC or correction bounds prevent tracking, the grid absorbs the remaining mismatch. Newly appended tail intervals are economically optimized without an existing grid target and acquire their reference when committed. Fresh candidate optimization is unchanged.


## Direct economic benefit time discount

Optional direct benefit weighting is evaluated only after both networks have solved. Let `g` be the full-weight window in hours, `h` the half-life, and `f` the minimum weight. The point weight at lead time `t` is `f + (1 - f) * 2 ** (-max(0, t - g) / h)`. Each interval uses the analytic average of this curve over its actual duration. Both retained and candidate economic costs use the same weights, preserving signed differences and invariance under splitting constant-flow intervals. Charging costs now and savings later are each weighted at their own time.

The time-weighted economic terms include transfer charges (including cycling), tag prices and policy prices, after existing tariff-deviation adjustments. Terminal energy uses the point weight at the horizon end, multiplied by any existing terminal tariff-confidence weight. SoC limit, buffer shortfall and deferrable-load requirement penalties are not discounted. The model’s primary/secondary objectives, forecast inputs, retained correction priorities and feasibility checks do not change.

The gate compares the resulting benefit against the existing threshold and minimum acceptance spacing. `benefit_before_time_discount` records the same-input score after tariff adjustments but before direct time weighting; raw plan objective costs remain available separately. Disabled defaults preserve existing behaviour. Smaller monetary thresholds still need enough margin to avoid accepting every near-term fluctuation.
