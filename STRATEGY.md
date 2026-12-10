# Ledger Sentinel r6 — strategy

Score is final BTC × (1 − worst drawdown) on an unseen 288-step window
that starts cold, so the bot budgets drawdown first and spends risk only
on statistically clear, broad trends. Round r6 keeps the r5 architecture
and changes three measured levers: probes may start a little earlier
(z72 > 0.55), the confirmed core is smaller (~60% instead of ~70%,
vol-scaled — the change that wins on most resampled paths, because the
drawdown term punishes give-backs twice), and a surviving probe promotes
to ~60% instead of ~50%.

## Signals

Per asset, from its own BTC-quoted closes only:

- `z_h = log-return over h steps / (vol48 × sqrt(h))` for h = 72 and 24,
  with partial horizons while history is short, so signals work from
  about 12 bars after a cold start. `vol48` is the standard deviation of
  the last up-to-48 log returns.
- `ret12`, and a 24-step breakout test (close at the window high).

## Two-stage position sizing

1. **Probe (30%).** Entered when `z72 > 0.55`, or `z24 > 1.4` with
   `z72 > 0.1`, plus `ret12 > 0` and a breakout — and only when at least
   two of the three assets are trending (`z72 > 0.25`): broad moves
   persist, single-asset pops revert. Only the strongest one or two
   trends are probed, and a second position is allowed only beside a
   profitable confirmed core. A strong broad signal (`z72 > 0.9`,
   breadth 3) goes straight to core size.
2. **Core (vol-scaled, ~60%).** A probe scales up when the trend
   confirms (`z72 > 1.1` with `ret12 > 0.4%`, or +1.5% from entry with
   breadth 3), or when it survives 24 steps without breaking (promote,
   ~60% vol-scaled). Core positions add while `z72 > 1.0`.

## Exits

- Probe: a 2% break below entry price (after a 3-step grace) ends it.
- Core: trailing stop `max(4%, 18×vol32)` below the peak close (2.5%
  floor when `z72 < 0.5`), or `z72 < −1.0` while under water.
- Equity guard: at 4% drawdown from the equity peak everything is sold
  and entries halt until drawdown recovers under 2%. New probes are
  blocked while drawdown exceeds 4%.
- After any exit, a 48-step cooldown before re-probing that asset.

## Eligibility and endgame

If no trade has filled by step 240, the bot buys 20% of the asset with
the best `ret12`, guaranteeing the one-filled-trade bar. No new buys
after step 282.

## Bookkeeping

The bot mirrors the engine exactly: pending orders fill at the asset's
next open (learned when its next line arrives), buys are sized against
a conservative equity that treats unconfirmed pending buys as spent and
never credits unconfirmed sells, and sell-100 always closes. All
arithmetic on money is integer pBTC. The bot is deterministic (no
randomness, no clock) and uses only the Python standard library.

## Validation

Chosen on cold walk-forward folds (4 × 72 steps) plus return-block
bootstraps, against the r5 incumbent as a black box: it beats r5 on the
practice window, on median folds, and on paired bootstrap wins across
two independent 48-seed sets, with parameter neighbours on a plateau
(core 50–65 and entry z 0.5–0.6 all pass) rather than a cliff.
