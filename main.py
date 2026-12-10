# Ledger Sentinel r6: drawdown-budgeted trend rotation for btc-ledger/v1.
#
# The score is final BTC times (1 - worst drawdown) over an unseen
# 288-step window that starts cold, so this bot spends risk only on
# statistically clear, broad trends and keeps its confirmed core smaller
# than the previous round: a ~60% core (vol-scaled) gives back far less
# in reversals, and the drawdown term of the score punishes every
# give-back twice. Design, chosen on cold walk-forward folds plus
# return-block bootstraps against the r5 incumbent (never on the
# practice window alone):
#
#   * partial-horizon z-scores, so signals work from ~12 bars after a
#     cold start;
#   * a two-stage probe -> core sizing ladder: a 30% probe on a broad
#     breakout, scaled to a vol-targeted core only on confirmation
#     (z72 > 1.1 with ret12 > 0.4%, a +1.5% gain with full breadth, or
#     24 steps of survival without breaking);
#   * exits that cut failures fast (2% probe stop, vol-scaled trailing
#     stop on cores) and an equity guard that flattens everything at
#     4% drawdown and halts new risk until it recovers under 2%;
#   * a late fallback at step 240 that guarantees at least one filled
#     trade, the eligibility bar.
#
# Round r6 changes versus r5, each measured on folds + bootstrap:
# the probe entry threshold drops to z72 > 0.55 (earlier broad-trend
# entries), the confirmed core shrinks from ~70% to ~60% (the lever
# that wins on most resampled paths: less drawdown drag), and a
# surviving probe promotes to ~60% instead of ~50%.
#
# Portfolio tracking mirrors the engine exactly: an order decided on
# an asset's line fills at that asset's next open, learned when its
# next line arrives (t == decision t + 15 min); a later line means
# the order was rejected. Buys are sized against a conservative
# equity that treats unconfirmed pending buys as already spent and
# never credits unconfirmed pending sells, so a buy is never
# rejected for insufficient BTC. Sell-100 always closes a position.
#
# Protocol: one JSON candle per line in, one JSON decision per line
# out, flushed immediately. Standard library only. Deterministic:
# no randomness, no clock, no environment reads.

import json
import math
import sys

STEP_MS = 15 * 60_000
PBTC = 10 ** 12
HOLD = {"action": "hold"}

P = {
    "z72_entry": 0.55,      # long-horizon z needed for a probe entry
    "z24_entry": 1.4,       # short-horizon z (alternative probe entry)
    "z72_floor": 0.1,       # short-z entries still need this much long z
    "breadth_z": 0.25,      # an asset counts toward breadth above this z72
    "breadth_min": 2,       # probes need at least this many assets trending
    "probe_pct": 30,        # first-stage position size
    "confirm_z": 1.1,       # probe confirms to core above this z72 (with ret12)
    "confirm_gain": 0.015,  # ... or this gain from entry price (with z + breadth)
    "confirm_ret12": 0.004,  # ret12 needed alongside confirm_z
    "promote_age": 24,      # a surviving probe promotes to core after this age
    "promote_z": 0.5,       # ... when z72 is still above this
    "promote_pct": 60,      # promoted core size (vol-scaled)
    "core_pct": 60,         # confirmed core size (vol-scaled)
    "probe_stop": 0.02,     # probe exits this far below entry price
    "probe_dd_block": 0.04,  # no new probes while equity drawdown exceeds this
    "z_exit": -1.0,         # core exit when long z falls below this (and under water)
    "trail_min": 0.04,      # core trailing stop floor (strong trend)
    "trail_min_weak": 0.025,  # core trailing stop floor (z72 < 0.5)
    "trail_vol_mult": 18.0,  # core trail = max(trail_min, mult*vol32)
    "dd_cap": 0.04,         # equity drawdown cap: sell all, halt entries
    "dd_resume": 0.02,      # resume entries once drawdown recovers under this
    "vol_ref": 0.004,       # reference per-step vol for size scaling
    "cooldown": 48,         # steps after an exit before re-probing that asset
    "late_step": 240,       # fallback window start (of 288)
    "no_buy_after": 282,    # no new buys this late (fee drag, no time to run)
}


def _after_fee(x):
    return x * 9970 // 10000


def _value(q, p):
    return q * p // PBTC


class AssetState:
    __slots__ = ("closes", "qty", "pending", "peak_close", "entry_step",
                 "exit_step", "stage", "entry_price")

    def __init__(self):
        self.closes = []
        self.qty = 0
        self.pending = None  # (side, t_decided, amount): spend for buys, qty for sells
        self.peak_close = 0
        self.entry_step = -1
        self.exit_step = -10 ** 9
        self.stage = 0       # 0 flat, 1 probe, 2 core
        self.entry_price = 0


class Bot:
    def __init__(self, params=None):
        self.p = dict(P)
        if params:
            self.p.update(params)
        self.assets = {}
        self.btc = PBTC
        self.step = -1
        self.last_t = None
        self.equity_peak = PBTC
        self.halted = False
        self.filled_trades = 0

    # ---------- portfolio bookkeeping ----------
    def _state(self, asset):
        st = self.assets.get(asset)
        if st is None:
            st = AssetState()
            self.assets[asset] = st
        return st

    def _apply_pending(self, st, t, open_):
        pend = st.pending
        if pend is None:
            return
        st.pending = None
        side, t_dec, amount = pend
        if t != t_dec + STEP_MS:
            return  # no candle at the next step: rejected, nothing changed
        if side == "buy":
            q = _after_fee(amount) * PBTC // open_
            if q == 0:
                return
            self.btc -= amount
            if st.qty == 0:
                st.entry_step = self.step
                st.entry_price = open_
                st.stage = 1
                st.peak_close = open_
            st.qty += q
            st.peak_close = max(st.peak_close, open_)
        else:
            gross = _value(amount, open_)
            self.btc += _after_fee(gross)
            st.qty -= amount
            if st.qty <= 0:
                st.qty = 0
                st.peak_close = 0
                st.entry_step = -1
                st.exit_step = self.step
                st.stage = 0
                st.entry_price = 0
        self.filled_trades += 1

    def _equity(self, conservative=False):
        e = self.btc
        for st in self.assets.values():
            if st.qty > 0 and st.closes:
                e += _value(st.qty, st.closes[-1])
            if conservative and st.pending is not None and st.pending[0] == "buy":
                e -= st.pending[2]  # treat unconfirmed buy spend as gone
        return e

    def _free_btc(self):
        waiting = 0
        for st in self.assets.values():
            if st.pending is not None and st.pending[0] == "buy":
                waiting += st.pending[2]
        return self.btc - waiting

    # ---------- signals ----------
    def _signals(self, st):
        closes = st.closes
        n = len(closes)
        if n < 9:
            return None
        rets = [math.log(closes[i] / closes[i - 1]) for i in range(1, n)]

        def vol(window):
            r = rets[-window:]
            if len(r) < 6:
                return None
            m = sum(r) / len(r)
            var = sum((x - m) ** 2 for x in r) / len(r)
            return math.sqrt(var) if var > 0 else None

        v48 = vol(48)
        if v48 is None or v48 <= 0:
            return None

        def z(h):
            hh = min(h, n - 1)
            if hh < 6:
                return 0.0
            ret = math.log(closes[-1] / closes[-1 - hh])
            return ret / (v48 * math.sqrt(hh))

        def ret(h):
            hh = min(h, n - 1)
            return closes[-1] / closes[-1 - hh] - 1.0

        look = closes[-24:] if n >= 24 else closes
        return {"z72": z(72), "z24": z(24), "ret12": ret(12),
                "breakout": closes[-1] >= max(look),
                "vol48": v48, "vol32": vol(32) or v48, "n": n}

    def _entry_ok(self, sig):
        if sig is None:
            return False
        p = self.p
        trend = sig["z72"] > p["z72_entry"] or (
            sig["z24"] > p["z24_entry"] and sig["z72"] > p["z72_floor"])
        return trend and sig["ret12"] > 0 and sig["breakout"]

    def _breadth(self, sigs):
        return sum(1 for s in sigs.values()
                   if s is not None and s["z72"] > self.p["breadth_z"])

    def _core_pct(self, sig):
        p = self.p
        scale = p["vol_ref"] / sig["vol48"] if sig["vol48"] > 0 else 1.0
        scale = max(0.7, min(1.15, scale))
        return int(max(40, min(80, round(p["core_pct"] * scale))))

    def _promote_pct(self, sig):
        p = self.p
        scale = p["vol_ref"] / sig["vol48"] if sig["vol48"] > 0 else 1.0
        scale = max(0.65, min(1.15, scale))
        return int(max(35, min(60, round(p["promote_pct"] * scale))))

    # ---------- decision ----------
    def decide(self, line):
        try:
            c = json.loads(line)
        except (ValueError, RecursionError):
            return HOLD
        if not isinstance(c, dict):
            return HOLD
        asset, t = c.get("asset"), c.get("t")
        o_s, c_s = c.get("open"), c.get("close")
        if not isinstance(asset, str) or type(t) is not int:
            return HOLD
        if not (isinstance(o_s, str) and o_s.isascii() and o_s.isdigit()
                and isinstance(c_s, str) and c_s.isascii() and c_s.isdigit()):
            return HOLD
        if len(o_s) > 20 or len(c_s) > 20:
            return HOLD
        open_, close = int(o_s), int(c_s)
        if open_ <= 0 or close <= 0:
            return HOLD

        if self.last_t is None or t != self.last_t:
            self.step += 1
            self.last_t = t
        st = self._state(asset)
        self._apply_pending(st, t, open_)
        st.closes.append(close)
        if st.qty > 0 and close > st.peak_close:
            st.peak_close = close

        p = self.p
        sigs = {a: self._signals(s) for a, s in self.assets.items()}
        sig = sigs.get(asset)

        # Equity drawdown guard (marked at latest closes, engine-style).
        equity = self._equity()
        if equity > self.equity_peak:
            self.equity_peak = equity
        dd = 1.0 - equity / self.equity_peak if self.equity_peak > 0 else 0.0
        if dd > p["dd_cap"]:
            self.halted = True
        elif self.halted and dd < p["dd_resume"]:
            self.halted = False

        held = st.qty > 0
        pos_pct = _value(st.qty, close) * 100 // equity if held and equity > 0 else 0

        # --- exits first: sell-100 is always safe ---
        if held:
            exit_now = False
            if self.halted:
                exit_now = True
            elif sig is not None and st.stage == 1:
                # probe: only a real price break kills it (chop wiggles do
                # not); ignore the first steps after the fill (open noise)
                if (self.step - st.entry_step) >= 3 and st.entry_price > 0 \
                        and close < st.entry_price * (1.0 - p["probe_stop"]):
                    exit_now = True
            elif sig is not None and st.stage == 2:
                floor = p["trail_min"] if sig["z72"] >= 0.5 else p["trail_min_weak"]
                trail = max(floor, p["trail_vol_mult"] * sig["vol32"])
                if (self.step - st.entry_step) >= 6 and st.peak_close > 0 \
                        and close < st.peak_close * (1.0 - trail):
                    exit_now = True
                elif sig["z72"] < p["z_exit"] and st.entry_price > 0 \
                        and close < st.entry_price:
                    exit_now = True
            if exit_now:
                st.pending = ("sell", t, st.qty)
                return {"action": "sell", "pct": 100}

        if self.halted or sig is None:
            return HOLD

        # --- probe confirmation: scale into a core position ---
        want_buy = False
        target = 0
        if held and st.stage == 1:
            confirmed = (
                sig["z72"] > p["confirm_z"] and sig["ret12"] > p["confirm_ret12"]
            ) or (
                st.entry_price > 0
                and close > st.entry_price * (1.0 + p["confirm_gain"])
                and sig["z72"] > 0.7 and self._breadth(sigs) >= 3
            ) or (
                sig["z72"] > 0.9 and self._breadth(sigs) >= 3 and sig["ret12"] > 0
            )
            if confirmed:
                st.stage = 2
                target = self._core_pct(sig)
                if pos_pct < target - 5:
                    want_buy = True
            elif (self.step - st.entry_step) >= p["promote_age"] \
                    and sig["z72"] > p["promote_z"] and sig["ret12"] > 0.0025 \
                    and st.entry_price > 0 and close >= st.entry_price * 0.995:
                # a probe that survived chop without breaking is a core
                # in waiting
                st.stage = 2
                target = self._core_pct(sig) if sig["z72"] > 0.9 \
                    else self._promote_pct(sig)
                if pos_pct < target - 5:
                    want_buy = True
        elif held and st.stage == 2:
            target = self._core_pct(sig)
            if sig["z72"] > 1.0 and pos_pct < target - 5:
                want_buy = True

        # --- new probes (breadth-gated: broad moves persist) ---
        if not held and not want_buy and dd <= p["probe_dd_block"]:
            n_positions = sum(
                1 for s in self.assets.values()
                if s.qty > 0 or (s.pending is not None and s.pending[0] == "buy"))
            cooled = (self.step - st.exit_step) >= p["cooldown"]
            breadth_ok = self._breadth(sigs) >= p["breadth_min"]
            if cooled and breadth_ok and self._entry_ok(sig):
                ranked = sorted(
                    ((s2["z72"], a) for a, s2 in sigs.items()
                     if s2 is not None and self._entry_ok(s2)),
                    reverse=True)
                top = [a for _, a in ranked[:2]]
                # a second position only beside a profitable confirmed core
                second_ok = n_positions == 0
                if not second_ok and sig["z72"] > 1.0:
                    for s3 in self.assets.values():
                        if s3.qty > 0 and s3.stage == 2 and s3.entry_price > 0 \
                                and s3.closes \
                                and s3.closes[-1] > s3.entry_price * 1.02:
                            second_ok = True
                if asset in top and second_ok:
                    want_buy = True
                    # a strong broad signal goes straight to core size
                    if sig["z72"] > 0.9 and self._breadth(sigs) >= 3 \
                            and sig["ret12"] > 0.003:
                        target = self._core_pct(sig)
                    else:
                        target = p["probe_pct"]

        # --- late fallback: guarantee >= 1 filled trade ---
        if not want_buy and self.filled_trades == 0 \
                and self.step >= p["late_step"] and not held:
            best = None
            for a, s2 in sigs.items():
                if s2 is None:
                    continue
                if best is None or s2["ret12"] > best[1]["ret12"]:
                    best = (a, s2)
            if best is not None and best[0] == asset:
                want_buy = True
                target = 20

        if not want_buy or self.step >= p["no_buy_after"]:
            return HOLD

        # Size the buy against conservative equity and free BTC.
        eq_cons = self._equity(conservative=True)
        if eq_cons <= 0:
            return HOLD
        current_pct = pos_pct if held else 0
        add_pct = target - current_pct
        if add_pct < 20:
            add_pct = 20 if not held else add_pct
            if add_pct < 20:
                return HOLD
        spend = eq_cons * add_pct // 100
        if spend > self._free_btc():
            # shrink to what free BTC allows, respecting the 20% floor
            eq_full = self._equity()
            max_pct = self._free_btc() * 100 // eq_full if eq_full > 0 else 0
            if max_pct < 20:
                return HOLD
            add_pct = int(max_pct)
            spend = eq_full * add_pct // 100
            if spend > self._free_btc():
                return HOLD
        if spend <= 0:
            return HOLD
        st.pending = ("buy", t, spend)
        return {"action": "buy", "pct": int(add_pct)}


def main():
    bot = Bot()
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(json.dumps(bot.decide(line), separators=(",", ":")) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
