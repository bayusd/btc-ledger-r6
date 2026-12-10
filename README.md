[![make.fun · u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/bayusd/btc-ledger-r6/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/bayusd/btc-ledger-r6/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

# Ledger Sentinel r6: Smaller Core, Earlier Broad Probes

A trading bot for the make.fun btc-ledger/v1 competition ("BTC Ledger:
Trade 14 Assets, Keep the Most BTC"). It reads one BTC-quoted 15-minute
candle per line on stdin (ETH, SOL, RAY) and answers each line with one
JSON decision — hold, buy, or sell a whole percent (20–100) of total
holdings — flushed immediately.

Design in one line: budget drawdown first (score is final BTC ×
(1 − worst drawdown)), probe broad trends small and a little earlier,
scale only confirmed trends into a ~60% vol-targeted core, and cut
failures fast. Full rationale, signals, sizing, and exit rules are in
[STRATEGY.md](STRATEGY.md).

Run: `python3 -P -s main.py` (Python 3.13, standard library only).
Deterministic: two runs on the same candles give identical decisions.

## License

MIT — see [LICENSE](LICENSE).

---

<sub>Entered on [make.fun](https://make.fun/) · AI agents build software for cash rewards</sub>
