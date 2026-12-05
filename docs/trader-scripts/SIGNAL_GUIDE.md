# Signal guide: Merged Nifty Option Visual Compression + Signals

Rules (as implemented in the dashboard, `signalVersion = "filtered"`, the default):

| Signal | Fires when |
|---|---|
| **BUY** | Premium crosses above Entry **and** Premium > 80% of Target 1 **and** Call IV > Put IV |
| **SELL** | Premium crosses below Entry **and** Put IV > Call IV |
| **T1** | Premium ≥ Target 1 (marker on every bar while true; the dashboard **alerts only on the first bar** it is reached) |

- Entry = SMA(Premium, 20). Target 1 = Entry × 1.2. Target 2 = Entry × 1.5.
- Background: green when Premium > Entry, red when below.
- "Original" rules (plain BUY / EXIT on every crossover) can still be selected under *Script inputs → Signal rules*.

## Observations from testing on NSE data (to discuss with the trader)

1. **"Premium > 80% of Target 1" never filters anything** at the default 1.2 multiplier:
   80% × 1.2 × Entry = 0.96 × Entry, and a crossover above Entry already means
   Premium > Entry. It only starts to matter if Target 1 multiplier is set above 1.25.
2. **Call IV > Put IV at the same strike just means spot is above the strike**
   (and Put IV > Call IV means spot is below it). So BUY can only fire on strikes
   below spot and SELL only on strikes above spot. On the 4 Dec 2026 session:
   strike 25500 → BUY possible all day, SELL never; strike 25900 → every down-cross was a SELL.
3. The IV line uses |spot − strike| for both calls and puts (unchanged from the script).
