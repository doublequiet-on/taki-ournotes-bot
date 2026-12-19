# L3: Pure bounded AST math evaluator and deterministic game probability helpers.
from __future__ import annotations

import ast
import bisect
from dataclasses import dataclass
from decimal import Decimal, DecimalException
from fractions import Fraction
import math
import random
import time
from typing import Any, Callable, Iterable, Iterator, Sequence

MAX_CODE_CHARS = 4000
MAX_AST_DEPTH = 64
MAX_STDOUT_CHARS = 2000
MAX_COLLECTION_SIZE = 100_000
MAX_STR_LEN = 100_000
MAX_INT_BITS = 256
MAX_ARITH_INT_BITS = 12_000
MAX_RECURSION = 32
MAX_FACTORIAL_N = 1000
MAX_COMB_N = 2000
MAX_PERM_N = 1000
MAX_CONVOLVE_SUPPORT = 50_000
MAX_CONVOLVE_WORK = 2_000_000
MAX_GACHA_TRIALS = 50_000
MAX_GACHA_PULLS = 5_000
MAX_FORMAT_WIDTH = 200
MAX_NORMALIZE_DEPTH = 32
_COMPACT_BINDING_MAX_ITEMS = 32
_COMPACT_BINDING_MAX_CHARS = 400
_DEADLINE_CHECK_STRIDE = 256
_GACHA_STRATEGIES = frozenset({"optimal_finish", "eager_exchange", "no_fragments", "no_sp", "direct_only"})
_SP_POLICIES = frozenset({"immediate", "end"})
_OFF_BANNER = "__off_banner__"
_JSON_PRIMITIVES = (type(None), bool, int, float, str)


class CalculatorError(ValueError):
    """Structured domain error for bounded calculation and probability helpers."""


@dataclass(frozen=True)
class CalculationResult:
    status: str
    result: object = None
    stdout: str = ""
    ops_used: int = 0
    elapsed_ms: int = 0
    error: str = ""

    def to_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "status": self.status,
            "ops_used": self.ops_used,
            "elapsed_ms": self.elapsed_ms,
        }
        if self.status == "ok":
            payload["result"] = self.result
        else:
            payload["error"] = self.error
            if self.result is not None:
                payload["result"] = self.result
        if self.stdout:
            payload["stdout"] = self.stdout
        if self.status == "ok" and self.error:
            payload["error"] = self.error
        return payload


# ---------------------------------------------------------------------------
# Pure probability, statistics and gacha simulation helpers
# ---------------------------------------------------------------------------


def _as_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, Fraction, Decimal)):
        raise CalculatorError(f"{name} must be a real number")
    out = float(value)
    if not math.isfinite(out):
        raise CalculatorError(f"{name} must be finite")
    return out


def _as_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise CalculatorError(f"{name} must be an integer")
    return value


def _collect_numbers(xs: Iterable[Any], name: str, *, min_len: int = 1) -> list[float]:
    if isinstance(xs, (str, bytes, dict)):
        raise CalculatorError(f"{name} expects a sequence or iterable of numbers")
    out: list[float] = []
    for item in xs:
        if len(out) >= MAX_COLLECTION_SIZE:
            raise CalculatorError(f"{name} exceeds MAX_COLLECTION_SIZE ({MAX_COLLECTION_SIZE})")
        out.append(_as_float(item, f"{name} element"))
    if len(out) < min_len:
        raise CalculatorError(f"{name} requires at least {min_len} value(s)")
    return out


def mean(xs: Iterable[Any]) -> float:
    """Arithmetic mean of a non-empty iterable of finite numbers."""
    vals = _collect_numbers(xs, "mean", min_len=1)
    return math.fsum(vals) / len(vals)


def median(xs: Iterable[Any]) -> float:
    """Median of a non-empty iterable of finite numbers."""
    vals = sorted(_collect_numbers(xs, "median", min_len=1))
    n = len(vals)
    mid = n // 2
    if n % 2 == 1:
        return vals[mid]
    return (vals[mid - 1] + vals[mid]) * 0.5


def stdev(xs: Iterable[Any]) -> float:
    """Sample standard deviation (n - 1 denominator) for at least 2 finite numbers."""
    vals = _collect_numbers(xs, "stdev", min_len=2)
    m = math.fsum(vals) / len(vals)
    sq = math.fsum((x - m) ** 2 for x in vals)
    return math.sqrt(sq / (len(vals) - 1))


def _quantile_sorted(vals: Sequence[float], q: float) -> float:
    # Linear interpolation (R type 7 / numpy default): pos = q * (n - 1).
    # Guarantees quantile(xs, 0) == min, quantile(xs, 0.5) == median, quantile(xs, 1) == max.
    n = len(vals)
    if n == 1:
        return float(vals[0])
    pos = q * (n - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(vals[lo])
    frac = pos - lo
    return float(vals[lo]) + frac * (float(vals[hi]) - float(vals[lo]))


def quantile(xs: Iterable[Any], q: float) -> float:
    """Linearly interpolated quantile (type-7, pos = q * (n - 1)) for 0 <= q <= 1."""
    qf = _as_float(q, "q")
    if qf < 0.0 or qf > 1.0:
        raise CalculatorError("q must be in [0, 1]")
    vals = sorted(_collect_numbers(xs, "quantile", min_len=1))
    return _quantile_sorted(vals, qf)


def quantiles(xs: Iterable[Any], qs: Iterable[Any]) -> list[float]:
    """Compute multiple type-7 linearly interpolated quantiles in one sort pass."""
    q_list = _collect_numbers(qs, "qs", min_len=0)
    for qf in q_list:
        if qf < 0.0 or qf > 1.0:
            raise CalculatorError("each quantile q must be in [0, 1]")
    vals = sorted(_collect_numbers(xs, "quantiles", min_len=1))
    return [_quantile_sorted(vals, qf) for qf in q_list]


def binom_pmf(n: int, k: int, p: float) -> float:
    """Exact/log-space Binomial(n, p) probability mass at k."""
    ni = _as_int(n, "n")
    ki = _as_int(k, "k")
    pf = _as_float(p, "p")
    if ni < 0:
        raise CalculatorError("n must be >= 0")
    if pf < 0.0 or pf > 1.0:
        raise CalculatorError("p must be in [0, 1]")
    if ki < 0 or ki > ni:
        return 0.0
    if pf == 0.0:
        return 1.0 if ki == 0 else 0.0
    if pf == 1.0:
        return 1.0 if ki == ni else 0.0
    if ni <= 50:
        return float(math.comb(ni, ki) * (pf ** ki) * ((1.0 - pf) ** (ni - ki)))
    log_p = (
        math.lgamma(ni + 1)
        - math.lgamma(ki + 1)
        - math.lgamma(ni - ki + 1)
        + ki * math.log(pf)
        + (ni - ki) * math.log1p(-pf)
    )
    if log_p < -745.0:
        return 0.0
    return math.exp(log_p)


def binom_cdf(n: int, k: int, p: float) -> float:
    """Binomial(n, p) cumulative distribution P(X <= k)."""
    ni = _as_int(n, "n")
    ki = _as_int(k, "k")
    pf = _as_float(p, "p")
    if ni < 0:
        raise CalculatorError("n must be >= 0")
    if ni > 10_000_000:
        raise CalculatorError("n exceeds binom_cdf limit (10_000_000)")
    if pf < 0.0 or pf > 1.0:
        raise CalculatorError("p must be in [0, 1]")
    if ki < 0:
        return 0.0
    if ki >= ni:
        return 1.0
    if pf == 0.0:
        return 1.0
    if pf == 1.0:
        return 0.0

    mode = int((ni + 1) * pf)
    if ki < mode:
        # Left tail: terms decrease monotonically from j = ki down to 0.
        term = binom_pmf(ni, ki, pf)
        total = term
        ratio_scale = (1.0 - pf) / pf
        for j in range(ki, 0, -1):
            if term == 0.0:
                break
            term *= (j / (ni - j + 1)) * ratio_scale
            total += term
            if term < total * 1e-16:
                break
        return min(1.0, max(0.0, total))

    # Right tail complement: terms decrease monotonically from j = ki + 1 up to ni.
    term = binom_pmf(ni, ki + 1, pf)
    tail = term
    ratio_scale = pf / (1.0 - pf)
    for j in range(ki + 1, ni):
        if term == 0.0:
            break
        term *= ((ni - j) / (j + 1)) * ratio_scale
        tail += term
        if term < tail * 1e-16:
            break
    return min(1.0, max(0.0, 1.0 - tail))


def at_least_one(n: int, p: float) -> float:
    """Probability 1 - (1 - p)^n of at least one hit in n independent trials."""
    ni = _as_int(n, "n")
    pf = _as_float(p, "p")
    if ni < 0:
        raise CalculatorError("n must be >= 0")
    if pf < 0.0 or pf > 1.0:
        raise CalculatorError("p must be in [0, 1]")
    if ni == 0 or pf == 0.0:
        return 0.0
    if pf == 1.0:
        return 1.0
    return -math.expm1(ni * math.log1p(-pf))


def _normalize_pmf_input(dist: Any, name: str) -> list[tuple[int, float]]:
    items: list[tuple[int, float]] = []
    if isinstance(dist, dict):
        if len(dist) > MAX_CONVOLVE_SUPPORT:
            raise CalculatorError(f"{name} support exceeds {MAX_CONVOLVE_SUPPORT}")
        for k, v in dist.items():
            ki = _as_int(k, f"{name} key")
            vf = _as_float(v, f"{name} value")
            if abs(vf) >= 1e-15:
                items.append((ki, vf))
    elif isinstance(dist, (list, tuple)):
        if len(dist) > MAX_CONVOLVE_SUPPORT:
            raise CalculatorError(f"{name} support exceeds {MAX_CONVOLVE_SUPPORT}")
        for idx, v in enumerate(dist):
            vf = _as_float(v, f"{name} value")
            if abs(vf) >= 1e-15:
                items.append((idx, vf))
    else:
        raise CalculatorError(f"{name} must be a dict[int, float] or sequence of floats")
    return items


def discrete_convolve(dist_a: Any, dist_b: Any) -> dict[int, float]:
    """Exact discrete convolution of two integer-keyed or sequence PMFs, pruning < 1e-15."""
    a_items = _normalize_pmf_input(dist_a, "dist_a")
    b_items = _normalize_pmf_input(dist_b, "dist_b")
    if len(a_items) * len(b_items) > MAX_CONVOLVE_WORK:
        raise CalculatorError(
            f"discrete_convolve work ({len(a_items)} * {len(b_items)}) exceeds limit ({MAX_CONVOLVE_WORK})"
        )
    acc: dict[int, float] = {}
    for ka, va in a_items:
        for kb, vb in b_items:
            s = ka + kb
            prev = acc.get(s)
            if prev is None:
                if len(acc) >= MAX_CONVOLVE_SUPPORT:
                    raise CalculatorError(f"discrete_convolve output support exceeds {MAX_CONVOLVE_SUPPORT}")
                acc[s] = va * vb
            else:
                acc[s] = prev + va * vb
    return {k: acc[k] for k in sorted(acc) if abs(acc[k]) >= 1e-15}


# ---------------------------------------------------------------------------
# Deterministic event-driven Monte Carlo gacha simulator
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _GachaTarget:
    index: int
    name: str
    rate: float
    guaranteed_rate: float
    copies: int
    already_owned: int
    exchangeable: bool
    sp_exchangeable: bool
    sp_pool_weight: float
    fragment_cost: int
    fragment_max: int
    dupe_fragments: int


@dataclass(frozen=True)
class _SpOffer:
    index: int
    kind: str  # "pick" or "random_pool"
    cost: int
    limit: int | None
    eligible_targets: tuple[int, ...]  # for pick: target indices; for random_pool: unique real target indices
    pool_outcomes: tuple[int, ...]  # for random_pool: target index or -1 for off-banner
    pool_cum_weights: tuple[float, ...]  # normalized CDF ending at 1.0


@dataclass(frozen=True)
class _ParsedGachaConfig:
    targets: tuple[_GachaTarget, ...]
    off_banner_rate: float
    guaranteed_off_banner_rate: float
    off_banner_fragments: int
    guaranteed_every: int
    free_pulls: int
    free_pulls_grant_points: bool
    free_pulls_grant_sp: bool
    points_per_pull: float
    exchange_cost: int
    exchange_limit: int | None
    sp_per_pull: float
    sp_offers: tuple[_SpOffer, ...]
    stars_per_pull: int
    strategy: str
    use_sp_policy: str
    trials: int
    seed: int
    max_pulls: int


def _parse_gacha_config(config: Any) -> _ParsedGachaConfig:
    if not isinstance(config, dict):
        raise CalculatorError("simulate_gacha config must be a dict")
    raw_targets = config.get("targets")
    if not isinstance(raw_targets, (list, tuple)) or not raw_targets:
        raise CalculatorError("targets must be a non-empty list of target dicts")
    if len(raw_targets) > 64:
        raise CalculatorError("targets cannot exceed 64 entries")

    targets: list[_GachaTarget] = []
    name_to_idx: dict[str, int] = {}
    for idx, raw in enumerate(raw_targets):
        if not isinstance(raw, dict):
            raise CalculatorError(f"target[{idx}] must be a dict")
        name = raw.get("name")
        if not isinstance(name, str) or not name or name == _OFF_BANNER:
            raise CalculatorError(f"target[{idx}].name must be a non-empty string")
        if name in name_to_idx:
            raise CalculatorError(f"duplicate target name: {name}")
        rate = _as_float(raw.get("rate", 0.0), f"target[{name}].rate")
        if rate < 0.0 or rate > 1.0:
            raise CalculatorError(f"target[{name}].rate must be in [0, 1]")
        g_rate_raw = raw.get("guaranteed_rate")
        g_rate = rate if g_rate_raw is None else _as_float(g_rate_raw, f"target[{name}].guaranteed_rate")
        if g_rate < 0.0 or g_rate > 1.0:
            raise CalculatorError(f"target[{name}].guaranteed_rate must be in [0, 1]")
        copies = _as_int(raw.get("copies", 1), f"target[{name}].copies")
        if copies < 0:
            raise CalculatorError(f"target[{name}].copies must be >= 0")
        already = _as_int(raw.get("already_owned", 0), f"target[{name}].already_owned")
        if already < 0:
            raise CalculatorError(f"target[{name}].already_owned must be >= 0")
        exchangeable = bool(raw.get("exchangeable", True))
        sp_exchangeable = bool(raw.get("sp_exchangeable", False))
        sp_pool_weight = _as_float(raw.get("sp_pool_weight", 0.0), f"target[{name}].sp_pool_weight")
        if sp_pool_weight < 0.0:
            raise CalculatorError(f"target[{name}].sp_pool_weight must be >= 0")
        frag_cost = _as_int(raw.get("fragment_cost_per_copy", 0), f"target[{name}].fragment_cost_per_copy")
        if frag_cost < 0:
            raise CalculatorError(f"target[{name}].fragment_cost_per_copy must be >= 0")
        if "fragment_max_copies" in raw and raw["fragment_max_copies"] is not None:
            frag_max = _as_int(raw["fragment_max_copies"], f"target[{name}].fragment_max_copies")
        else:
            frag_max = copies if frag_cost > 0 else 0
        if frag_max < 0:
            raise CalculatorError(f"target[{name}].fragment_max_copies must be >= 0")
        dupe_frags = _as_int(raw.get("dupe_fragments", 0), f"target[{name}].dupe_fragments")
        if dupe_frags < 0:
            raise CalculatorError(f"target[{name}].dupe_fragments must be >= 0")

        name_to_idx[name] = idx
        targets.append(
            _GachaTarget(
                index=idx,
                name=name,
                rate=rate,
                guaranteed_rate=g_rate,
                copies=copies,
                already_owned=already,
                exchangeable=exchangeable,
                sp_exchangeable=sp_exchangeable,
                sp_pool_weight=sp_pool_weight,
                fragment_cost=frag_cost,
                fragment_max=frag_max,
                dupe_fragments=dupe_frags,
            )
        )

    off_rate = _as_float(config.get("off_banner_ssr_rate", 0.0), "off_banner_ssr_rate")
    if off_rate < 0.0 or off_rate > 1.0:
        raise CalculatorError("off_banner_ssr_rate must be in [0, 1]")
    g_off_raw = config.get("guaranteed_off_banner_ssr_rate")
    g_off_rate = off_rate if g_off_raw is None else _as_float(g_off_raw, "guaranteed_off_banner_ssr_rate")
    if g_off_rate < 0.0 or g_off_rate > 1.0:
        raise CalculatorError("guaranteed_off_banner_ssr_rate must be in [0, 1]")

    normal_sum = math.fsum(t.rate for t in targets) + off_rate
    guar_sum = math.fsum(t.guaranteed_rate for t in targets) + g_off_rate
    if normal_sum > 1.0 + 1e-9:
        raise CalculatorError(f"normal SSR rates sum to {normal_sum:.6f} > 1.0")
    if guar_sum > 1.0 + 1e-9:
        raise CalculatorError(f"guaranteed SSR rates sum to {guar_sum:.6f} > 1.0")

    off_frags = _as_int(config.get("off_banner_ssr_fragments", 0), "off_banner_ssr_fragments")
    if off_frags < 0:
        raise CalculatorError("off_banner_ssr_fragments must be >= 0")
    guaranteed_every = _as_int(config.get("guaranteed_every", 0), "guaranteed_every")
    if guaranteed_every < 0:
        raise CalculatorError("guaranteed_every must be >= 0")
    free_pulls = _as_int(config.get("free_pulls", 0), "free_pulls")
    if free_pulls < 0:
        raise CalculatorError("free_pulls must be >= 0")
    free_pts = bool(config.get("free_pulls_grant_points", False))
    free_sp = bool(config.get("free_pulls_grant_sp", False))
    pts_per_pull = _as_float(config.get("points_per_pull", 1.0), "points_per_pull")
    if pts_per_pull < 0.0:
        raise CalculatorError("points_per_pull must be >= 0")
    exchange_cost = _as_int(config.get("exchange_cost", 0), "exchange_cost")
    if exchange_cost < 0:
        raise CalculatorError("exchange_cost must be >= 0")
    raw_ex_limit = config.get("exchange_limit")
    exchange_limit: int | None
    if raw_ex_limit is None:
        exchange_limit = None
    else:
        exchange_limit = _as_int(raw_ex_limit, "exchange_limit")
        if exchange_limit < 0:
            raise CalculatorError("exchange_limit must be >= 0")
    sp_per_pull = _as_float(config.get("sp_per_pull", 0.0), "sp_per_pull")
    if sp_per_pull < 0.0:
        raise CalculatorError("sp_per_pull must be >= 0")
    stars_per_pull = _as_int(config.get("stars_per_pull", 0), "stars_per_pull")
    if stars_per_pull < 0:
        raise CalculatorError("stars_per_pull must be >= 0")

    strategy = config.get("strategy", "optimal_finish")
    if not isinstance(strategy, str) or strategy not in _GACHA_STRATEGIES:
        raise CalculatorError(f"unsupported strategy: {strategy!r}")
    use_sp_policy = config.get("use_sp_policy", "immediate")
    if not isinstance(use_sp_policy, str) or use_sp_policy not in _SP_POLICIES:
        raise CalculatorError(f"unsupported use_sp_policy: {use_sp_policy!r}")

    trials = _as_int(config.get("trials", 10_000), "trials")
    if trials < 1 or trials > MAX_GACHA_TRIALS:
        raise CalculatorError(f"trials must be in [1, {MAX_GACHA_TRIALS}]")
    seed = _as_int(config.get("seed", 42), "seed")
    max_pulls = _as_int(config.get("max_pulls", 5_000), "max_pulls")
    if max_pulls < 1 or max_pulls > MAX_GACHA_PULLS:
        raise CalculatorError(f"max_pulls must be in [1, {MAX_GACHA_PULLS}]")

    raw_offers = config.get("sp_offers") or ()
    if not isinstance(raw_offers, (list, tuple)):
        raise CalculatorError("sp_offers must be a list of dicts")
    if len(raw_offers) > 32:
        raise CalculatorError("sp_offers cannot exceed 32 entries")

    default_pick_targets = tuple(t.index for t in targets if t.sp_exchangeable)
    if not default_pick_targets:
        default_pick_targets = tuple(t.index for t in targets)

    offers: list[_SpOffer] = []
    for o_idx, raw_o in enumerate(raw_offers):
        if not isinstance(raw_o, dict):
            raise CalculatorError(f"sp_offers[{o_idx}] must be a dict")
        kind = raw_o.get("kind")
        if kind not in ("pick", "random_pool"):
            raise CalculatorError(f"sp_offers[{o_idx}].kind must be 'pick' or 'random_pool'")
        cost = _as_int(raw_o.get("cost", 0), f"sp_offers[{o_idx}].cost")
        if cost <= 0:
            raise CalculatorError(f"sp_offers[{o_idx}].cost must be > 0")
        raw_lim = raw_o.get("limit")
        if raw_lim is None:
            lim: int | None = None
        else:
            lim = _as_int(raw_lim, f"sp_offers[{o_idx}].limit")
            if lim < 0:
                raise CalculatorError(f"sp_offers[{o_idx}].limit must be >= 0")

        if kind == "pick":
            raw_t = raw_o.get("targets")
            if raw_t is None:
                elig = default_pick_targets
            else:
                if not isinstance(raw_t, (list, tuple)) or not raw_t:
                    raise CalculatorError(f"sp_offers[{o_idx}].targets must be a non-empty list")
                elig_list: list[int] = []
                for nm in raw_t:
                    if not isinstance(nm, str) or nm not in name_to_idx:
                        raise CalculatorError(f"unknown target in sp_offers[{o_idx}].targets: {nm!r}")
                    t_i = name_to_idx[nm]
                    if t_i not in elig_list:
                        elig_list.append(t_i)
                elig = tuple(elig_list)
            offers.append(
                _SpOffer(
                    index=o_idx,
                    kind="pick",
                    cost=cost,
                    limit=lim,
                    eligible_targets=elig,
                    pool_outcomes=(),
                    pool_cum_weights=(),
                )
            )
        else:
            raw_pool = raw_o.get("pool")
            entries: list[tuple[int, float]] = []
            if raw_pool is None:
                for t in targets:
                    if t.sp_pool_weight > 0.0:
                        entries.append((t.index, t.sp_pool_weight))
            elif isinstance(raw_pool, dict):
                for nm, w in raw_pool.items():
                    if not isinstance(nm, str):
                        raise CalculatorError(f"sp_offers[{o_idx}].pool keys must be strings")
                    wf = _as_float(w, f"sp_offers[{o_idx}].pool[{nm}]")
                    if wf < 0.0:
                        raise CalculatorError(f"sp_offers[{o_idx}].pool[{nm}] weight must be >= 0")
                    if wf == 0.0:
                        continue
                    if nm == _OFF_BANNER:
                        entries.append((-1, wf))
                    elif nm in name_to_idx:
                        entries.append((name_to_idx[nm], wf))
                    else:
                        raise CalculatorError(f"unknown target in sp_offers[{o_idx}].pool: {nm!r}")
            elif isinstance(raw_pool, (list, tuple)):
                for nm in raw_pool:
                    if not isinstance(nm, str):
                        raise CalculatorError(f"sp_offers[{o_idx}].pool entries must be strings")
                    if nm == _OFF_BANNER:
                        entries.append((-1, 1.0))
                    elif nm in name_to_idx:
                        entries.append((name_to_idx[nm], 1.0))
                    else:
                        raise CalculatorError(f"unknown target in sp_offers[{o_idx}].pool: {nm!r}")
            else:
                raise CalculatorError(f"sp_offers[{o_idx}].pool must be a dict or list")

            if not entries:
                raise CalculatorError(f"sp_offers[{o_idx}].pool must have positive total weight")
            total_w = math.fsum(w for _, w in entries)
            if total_w <= 0.0:
                raise CalculatorError(f"sp_offers[{o_idx}].pool must have positive total weight")
            outcomes: list[int] = []
            cum_w: list[float] = []
            acc = 0.0
            real_targets: list[int] = []
            for out_idx, w in entries:
                acc += w
                outcomes.append(out_idx)
                cum_w.append(acc / total_w)
                if out_idx >= 0 and out_idx not in real_targets:
                    real_targets.append(out_idx)
            cum_w[-1] = 1.0
            offers.append(
                _SpOffer(
                    index=o_idx,
                    kind="random_pool",
                    cost=cost,
                    limit=lim,
                    eligible_targets=tuple(real_targets),
                    pool_outcomes=tuple(outcomes),
                    pool_cum_weights=tuple(cum_w),
                )
            )

    return _ParsedGachaConfig(
        targets=tuple(targets),
        off_banner_rate=off_rate,
        guaranteed_off_banner_rate=g_off_rate,
        off_banner_fragments=off_frags,
        guaranteed_every=guaranteed_every,
        free_pulls=free_pulls,
        free_pulls_grant_points=free_pts,
        free_pulls_grant_sp=free_sp,
        points_per_pull=pts_per_pull,
        exchange_cost=exchange_cost,
        exchange_limit=exchange_limit,
        sp_per_pull=sp_per_pull,
        sp_offers=tuple(offers),
        stars_per_pull=stars_per_pull,
        strategy=strategy,
        use_sp_policy=use_sp_policy,
        trials=trials,
        seed=seed,
        max_pulls=max_pulls,
    )


def _build_hit_table(rates: Sequence[float], off_rate: float) -> tuple[float, tuple[int, ...], tuple[float, ...]]:
    total = math.fsum(rates) + off_rate
    if total <= 0.0:
        return 0.0, (), ()
    outcomes: list[int] = []
    cums: list[float] = []
    acc = 0.0
    for idx, r in enumerate(rates):
        if r > 0.0:
            acc += r
            outcomes.append(idx)
            cums.append(acc / total)
    if off_rate > 0.0:
        acc += off_rate
        outcomes.append(-1)
        cums.append(1.0)
    else:
        cums[-1] = 1.0
    return min(1.0, total), tuple(outcomes), tuple(cums)


def _compute_sp_thresholds(offers: Sequence[_SpOffer], max_total_copies: int, max_sp_possible: float) -> tuple[int, ...]:
    if not offers or max_sp_possible <= 0.0:
        return ()
    cap = int(math.floor(max_sp_possible + 1e-9))
    if cap <= 0:
        return ()
    reachable: set[int] = {0}
    for offer in offers:
        if offer.limit == 0:
            continue
        max_uses = cap // offer.cost
        if offer.limit is not None:
            max_uses = min(max_uses, offer.limit)
        if offer.kind == "pick":
            max_uses = min(max_uses, max_total_copies)
        if max_uses <= 0:
            continue
        # Bounded knapsack expansion; cap reachable size to stay O(1) memory.
        next_set = set(reachable)
        for base in reachable:
            for k in range(1, max_uses + 1):
                val = base + k * offer.cost
                if val > cap:
                    break
                next_set.add(val)
                if len(next_set) > 4096:
                    break
            if len(next_set) > 4096:
                break
        reachable = next_set
    reachable.discard(0)
    return tuple(sorted(reachable))


def _completion_stats(completed: Sequence[int], trials: int, *, full: bool) -> dict[str, float | int | None]:
    # All censored trials exceed the common total-pull cap. Paid draws are a
    # nondecreasing function of total draws. Rank against all trials, never
    # interpolate a completion percentile into the unobserved tail.
    n = len(completed)
    percentiles = (50, 75, 90, 95, 99) if full else (50, 90, 95, 99)
    result: dict[str, float | int | None] = {
        "mean": round(math.fsum(completed) / trials, 4) if n == trials else None,
    }
    for percent in percentiles:
        rank = (percent * trials + 99) // 100
        result[f"p{percent}"] = completed[rank - 1] if rank <= n else None
    result["median"] = result["p50"]
    if full:
        result["min"] = completed[0] if n else None
        result["max"] = completed[-1] if n == trials else None
    return result


def _finish_without_sp(
    rem: list[int],
    avail_ex: int,
    frags_avail: int,
    frag_rem_cap: list[int],
    n_targets: int,
    exchangeable: tuple[bool, ...],
    use_points: bool,
    all_targets_exchangeable: bool,
    non_ex_indices: tuple[int, ...],
    ex_frag_indices: tuple[int, ...],
    frag_cost: tuple[int, ...],
    min_frag_cost: int,
) -> tuple[bool, int, int, int]:
    """Exact O(T) check for finishing `rem` using point exchanges + fragments.
    Returns (ok, exchanges_needed, frag_copies_needed, frags_spent) minimizing fragment usage."""
    frags_left = frags_avail
    frag_bought = 0
    if not all_targets_exchangeable:
        for i in non_ex_indices:
            r = rem[i]
            if r > 0:
                fc = frag_cost[i]
                if fc <= 0 or r > frag_rem_cap[i]:
                    return False, 0, 0, 0
                cost_need = r * fc
                if cost_need > frags_left:
                    return False, 0, 0, 0
                frags_left -= cost_need
                frag_bought += r
    ex_needed = 0
    if use_points:
        if all_targets_exchangeable:
            for i in range(n_targets):
                ex_needed += rem[i]
        else:
            for i in range(n_targets):
                if exchangeable[i]:
                    ex_needed += rem[i]

    if ex_needed <= avail_ex:
        return True, ex_needed, frag_bought, frags_avail - frags_left

    deficit = ex_needed - avail_ex
    if not ex_frag_indices or frags_left < min_frag_cost:
        return False, 0, 0, 0

    for i in ex_frag_indices:
        r = rem[i]
        if r <= 0:
            continue
        cap_i = frag_rem_cap[i]
        if cap_i <= 0:
            continue
        fc = frag_cost[i]
        can_buy = frags_left // fc
        take = r if r < cap_i else cap_i
        if can_buy < take:
            take = can_buy
        if deficit < take:
            take = deficit
        if take > 0:
            frags_left -= take * fc
            frag_bought += take
            deficit -= take
            if deficit == 0:
                return True, avail_ex, frag_bought, frags_avail - frags_left
    return False, 0, 0, 0


def _apply_pick_spec(
    cur_rem: list[int],
    ordered: tuple[int, ...],
    units: int,
    frag_rem_cap: list[int],
) -> list[int]:
    nxt = cur_rem[:]
    left = units
    for t_i in ordered:
        if left == 0:
            break
        excess = nxt[t_i] - frag_rem_cap[t_i]
        if excess > 0:
            take = excess if excess < left else left
            nxt[t_i] -= take
            left -= take
    for t_i in ordered:
        if left == 0:
            break
        r = nxt[t_i]
        if r > 0:
            take = r if r < left else left
            nxt[t_i] -= take
            left -= take
    return nxt


def _apply_pick_spec_nonex_first(
    cur_rem: list[int],
    ordered: tuple[int, ...],
    units: int,
    frag_rem_cap: list[int],
    exchangeable: tuple[bool, ...],
) -> list[int]:
    """Allocate SP picks to non-exchangeable targets before exchangeable ones."""
    nxt = cur_rem[:]
    left = units
    for t_i in ordered:
        if left == 0:
            break
        if exchangeable[t_i]:
            continue
        excess = nxt[t_i] - frag_rem_cap[t_i]
        if excess > 0:
            take = excess if excess < left else left
            nxt[t_i] -= take
            left -= take
    for t_i in ordered:
        if left == 0:
            break
        if exchangeable[t_i]:
            continue
        r = nxt[t_i]
        if r > 0:
            take = r if r < left else left
            nxt[t_i] -= take
            left -= take
    for t_i in ordered:
        if left == 0:
            break
        if not exchangeable[t_i]:
            continue
        excess = nxt[t_i] - frag_rem_cap[t_i]
        if excess > 0:
            take = excess if excess < left else left
            nxt[t_i] -= take
            left -= take
    for t_i in ordered:
        if left == 0:
            break
        if not exchangeable[t_i]:
            continue
        r = nxt[t_i]
        if r > 0:
            take = r if r < left else left
            nxt[t_i] -= take
            left -= take
    return nxt


def _pick_spec_candidates(
    cur_rem: list[int],
    ordered: tuple[int, ...],
    units: int,
    frag_rem_cap: list[int],
    exchangeable: tuple[bool, ...],
    all_targets_exchangeable: bool,
) -> tuple[list[int], ...]:
    primary = _apply_pick_spec(cur_rem, ordered, units, frag_rem_cap)
    if all_targets_exchangeable:
        return (primary,)
    alt = _apply_pick_spec_nonex_first(cur_rem, ordered, units, frag_rem_cap, exchangeable)
    if alt == primary:
        return (primary,)
    return (primary, alt)


def _solve_deterministic_finish(
    rem: list[int],
    avail_ex: int,
    frags_avail: int,
    frag_rem_cap: list[int],
    sp_avail: float,
    offer_used: list[int],
    pick_specs: tuple[tuple[int, int, int, tuple[int, ...], tuple[int, ...]], ...],
    single_pick: tuple[int, int, int, tuple[int, ...], tuple[int, ...]] | None,
    min_pick_cost: int,
    n_targets: int,
    exchangeable: tuple[bool, ...],
    use_points: bool,
    all_targets_exchangeable: bool,
    non_ex_indices: tuple[int, ...],
    ex_frag_indices: tuple[int, ...],
    frag_cost: tuple[int, ...],
    min_frag_cost: int,
) -> tuple[bool, int, int, int, int, int]:
    """Return (ok, pt_ex_used, sp_offers_used, sp_cost_spent, frag_copies_used, frags_spent)."""
    if not pick_specs or sp_avail + 1e-12 < min_pick_cost:
        ok, pt_u, fr_u, fr_s = _finish_without_sp(
            rem, avail_ex, frags_avail, frag_rem_cap, n_targets, exchangeable,
            use_points, all_targets_exchangeable, non_ex_indices, ex_frag_indices, frag_cost, min_frag_cost,
        )
        return ok, pt_u, 0, 0, fr_u, fr_s

    ok0, pt0, fr0, fr_s0 = _finish_without_sp(
        rem, avail_ex, frags_avail, frag_rem_cap, n_targets, exchangeable,
        use_points, all_targets_exchangeable, non_ex_indices, ex_frag_indices, frag_cost, min_frag_cost,
    )
    if ok0 and fr0 == 0:
        return True, pt0, 0, 0, 0, 0

    best: tuple[int, int, int, int, int] | None = (fr_s0, fr0, 0, pt0, 0) if ok0 else None

    if single_pick is not None:
        o_idx, o_cost, o_lim, o_elig, o_ord = single_pick
        lim_left = o_lim - offer_used[o_idx]
        if lim_left > 0:
            elig_rem = 0
            for t_i in o_elig:
                elig_rem += rem[t_i]
            max_u = int((sp_avail + 1e-12) // o_cost)
            if lim_left < max_u:
                max_u = lim_left
            if elig_rem < max_u:
                max_u = elig_rem
            for u in range(max_u, 0, -1):
                for nxt_rem in _pick_spec_candidates(
                    rem, o_ord, u, frag_rem_cap, exchangeable, all_targets_exchangeable
                ):
                    ok, pt_u, fr_u, fr_s = _finish_without_sp(
                        nxt_rem, avail_ex, frags_avail, frag_rem_cap, n_targets, exchangeable,
                        use_points, all_targets_exchangeable, non_ex_indices, ex_frag_indices, frag_cost, min_frag_cost,
                    )
                    if ok:
                        cand = (fr_s, fr_u, u, pt_u, u * o_cost)
                        if best is None or cand < best:
                            best = cand
                        if fr_s == 0:
                            break
                if best is not None and best[0] == 0:
                    break
        if best is None:
            return False, 0, 0, 0, 0, 0
        fr_s, fr_u, sp_u, pt_u, sp_spent_v = best
        return True, pt_u, sp_u, sp_spent_v, fr_u, fr_s

    n_pick = len(pick_specs)

    def _dfs(p_idx: int, sp_left: float, cur_rem: list[int], sp_u: int, sp_spent_v: int) -> None:
        nonlocal best
        if p_idx == n_pick:
            if sp_u == 0:
                return
            ok, pt_u, fr_u, fr_s = _finish_without_sp(
                cur_rem, avail_ex, frags_avail, frag_rem_cap, n_targets, exchangeable,
                use_points, all_targets_exchangeable, non_ex_indices, ex_frag_indices, frag_cost, min_frag_cost,
            )
            if ok:
                cand = (fr_s, fr_u, sp_u, pt_u, sp_spent_v)
                if best is None or cand < best:
                    best = cand
            return

        o_idx, o_cost, o_lim, o_elig, o_ord = pick_specs[p_idx]
        elig_rem = 0
        for t_i in o_elig:
            elig_rem += cur_rem[t_i]
        max_u = int((sp_left + 1e-12) // o_cost)
        lim_left = o_lim - offer_used[o_idx]
        if lim_left < max_u:
            max_u = lim_left
        if elig_rem < max_u:
            max_u = elig_rem
        if max_u < 0:
            max_u = 0

        for u in range(max_u, -1, -1):
            if u == 0:
                _dfs(p_idx + 1, sp_left, cur_rem, sp_u, sp_spent_v)
            else:
                for nxt_rem in _pick_spec_candidates(
                    cur_rem, o_ord, u, frag_rem_cap, exchangeable, all_targets_exchangeable
                ):
                    _dfs(p_idx + 1, sp_left - u * o_cost, nxt_rem, sp_u + u, sp_spent_v + u * o_cost)
                    if best is not None and best[0] == 0:
                        return

    _dfs(0, sp_avail, rem, 0, 0)
    if best is None:
        return False, 0, 0, 0, 0, 0
    fr_s, fr_u, sp_u, pt_u, sp_spent_v = best
    return True, pt_u, sp_u, sp_spent_v, fr_u, fr_s


def _can_potentially_finish_with_random_sp(
    rem: list[int],
    avail_ex: int,
    frags_avail: int,
    frag_rem_cap: list[int],
    sp_avail: float,
    offer_used: list[int],
    rand_specs: tuple[tuple[int, int, int, tuple[int, ...], tuple[int, ...], tuple[float, ...]], ...],
    min_rand_cost: int,
    pick_specs: tuple[tuple[int, int, int, tuple[int, ...], tuple[int, ...]], ...],
    single_pick: tuple[int, int, int, tuple[int, ...], tuple[int, ...]] | None,
    min_pick_cost: int,
    n_targets: int,
    exchangeable: tuple[bool, ...],
    use_points: bool,
    all_targets_exchangeable: bool,
    non_ex_indices: tuple[int, ...],
    ex_frag_indices: tuple[int, ...],
    frag_cost: tuple[int, ...],
    min_frag_cost: int,
) -> tuple[int, int, int, tuple[int, ...], tuple[int, ...], tuple[float, ...]] | None:
    if not rand_specs or sp_avail + 1e-12 < min_rand_cost:
        return None
    chosen = None
    for spec in rand_specs:
        o_idx, o_cost, o_lim, o_elig, _, _ = spec
        if offer_used[o_idx] >= o_lim or sp_avail + 1e-12 < o_cost:
            continue
        for t_i in o_elig:
            if rem[t_i] > 0:
                chosen = spec
                break
        if chosen is not None:
            break
    if chosen is None:
        return None

    sim_rem = rem[:]
    sim_sp = sp_avail
    sim_used = offer_used[:]
    for spec in rand_specs:
        o_idx, o_cost, o_lim, o_elig, _, _ = spec
        while sim_sp + 1e-12 >= o_cost and sim_used[o_idx] < o_lim:
            hit_t = -1
            for t_i in o_elig:
                if sim_rem[t_i] > 0:
                    hit_t = t_i
                    break
            if hit_t < 0:
                break
            sim_rem[hit_t] -= 1
            sim_sp -= o_cost
            sim_used[o_idx] += 1
    ok, _, _, _, _, _ = _solve_deterministic_finish(
        sim_rem, avail_ex, frags_avail, frag_rem_cap, sim_sp, sim_used,
        pick_specs, single_pick, min_pick_cost, n_targets, exchangeable,
        use_points, all_targets_exchangeable, non_ex_indices, ex_frag_indices, frag_cost, min_frag_cost,
    )
    return chosen if ok else None


def simulate_gacha(config: dict[str, Any], *, _deadline: float | None = None) -> dict[str, Any]:
    """Native-speed deterministic event-driven Monte Carlo gacha simulator."""
    cfg = _parse_gacha_config(config)
    targets = cfg.targets
    n_targets = len(targets)
    copies = [t.copies for t in targets]
    init_owned = [min(t.already_owned, t.copies) for t in targets]
    init_rem = [copies[i] - init_owned[i] for i in range(n_targets)]
    init_rem_total = sum(init_rem)
    exchangeable = tuple(t.exchangeable for t in targets)
    dupe_frags = tuple(t.dupe_fragments for t in targets)

    use_points = cfg.strategy != "direct_only" and cfg.exchange_cost > 0 and (
        cfg.exchange_limit is None or cfg.exchange_limit > 0
    )
    use_frags = cfg.strategy not in ("direct_only", "no_fragments")
    use_sp = cfg.strategy not in ("direct_only", "no_sp") and cfg.sp_per_pull > 0.0 and bool(cfg.sp_offers)

    frag_cost = tuple(t.fragment_cost if use_frags else 0 for t in targets)
    frag_max = [t.fragment_max if (use_frags and t.fragment_cost > 0) else 0 for t in targets]
    frag_indices_asc = tuple(
        sorted((i for i in range(n_targets) if frag_cost[i] > 0 and frag_max[i] > 0), key=lambda i: frag_cost[i])
    )
    min_frag_cost = frag_cost[frag_indices_asc[0]] if frag_indices_asc else 0
    frag_total_cap = sum(frag_max)
    any_exchangeable = any(exchangeable) and use_points
    init_ex_rem_total = sum(init_rem[i] for i in range(n_targets) if exchangeable[i]) if any_exchangeable else 0

    active_offers = tuple(o for o in cfg.sp_offers if use_sp and (o.limit is None or o.limit > 0))
    pick_offers = tuple(o for o in active_offers if o.kind == "pick")
    rand_offers = tuple(o for o in active_offers if o.kind == "random_pool")
    min_pick_cost = min((o.cost for o in pick_offers), default=0)
    min_rand_cost = min((o.cost for o in rand_offers), default=0)
    has_pick_offers = bool(pick_offers)
    has_rand_offers = bool(rand_offers)

    big_lim = init_rem_total + cfg.max_pulls + 1
    pick_specs = tuple(
        (
            o.index,
            o.cost,
            big_lim if o.limit is None else o.limit,
            o.eligible_targets,
            tuple(
                sorted(
                    o.eligible_targets,
                    key=lambda t_i: (
                        1 if (exchangeable[t_i] and use_points) else 0,
                        0 if (frag_cost[t_i] == 0 or frag_max[t_i] == 0) else 1,
                        -frag_cost[t_i],
                    ),
                )
            ),
        )
        for o in pick_offers
    )
    rand_specs = tuple(
        (
            o.index,
            o.cost,
            big_lim if o.limit is None else o.limit,
            o.eligible_targets,
            o.pool_outcomes,
            o.pool_cum_weights,
        )
        for o in rand_offers
    )
    all_specs = tuple(
        (
            o.index,
            o.kind == "pick",
            o.cost,
            big_lim if o.limit is None else o.limit,
            o.eligible_targets,
            o.pool_outcomes,
            o.pool_cum_weights,
        )
        for o in active_offers
    )
    pick_limit_total = sum(spec[2] for spec in pick_specs)
    single_pick = pick_specs[0] if len(pick_specs) == 1 else None
    single_pick_cost = single_pick[1] if single_pick is not None else 0
    single_pick_lim = single_pick[2] if single_pick is not None else 0

    if cfg.guaranteed_every == 1:
        normal_p, normal_out, normal_cum = _build_hit_table(
            [t.guaranteed_rate for t in targets], cfg.guaranteed_off_banner_rate
        )
        has_distinct_guar = False
        guar_p, guar_out, guar_cum = 0.0, (), ()
    else:
        normal_p, normal_out, normal_cum = _build_hit_table([t.rate for t in targets], cfg.off_banner_rate)
        has_distinct_guar = cfg.guaranteed_every > 1 and (
            any(abs(t.guaranteed_rate - t.rate) > 1e-15 for t in targets)
            or abs(cfg.guaranteed_off_banner_rate - cfg.off_banner_rate) > 1e-15
        )
        if has_distinct_guar:
            guar_p, guar_out, guar_cum = _build_hit_table(
                [t.guaranteed_rate for t in targets], cfg.guaranteed_off_banner_rate
            )
        else:
            guar_p, guar_out, guar_cum = 0.0, (), ()

    n_norm_out = len(normal_out)
    n_guar_out = len(guar_out)
    inv_log_q_normal = (1.0 / math.log1p(-normal_p)) if 0.0 < normal_p < 1.0 else 0.0
    inv_log_q_guar = (1.0 / math.log1p(-guar_p)) if 0.0 < guar_p < 1.0 else 0.0
    g_every = cfg.guaranteed_every
    g_minus_1 = g_every - 1

    max_pulls = cfg.max_pulls
    free_pulls = cfg.free_pulls
    free_pts = cfg.free_pulls_grant_points
    free_sp = cfg.free_pulls_grant_sp
    pts_rate = cfg.points_per_pull
    pts_rate_is_one = pts_rate == 1.0
    sp_rate = cfg.sp_per_pull
    sp_rate_is_one = sp_rate == 1.0
    ex_cost = cfg.exchange_cost
    ex_limit = cfg.exchange_limit
    ex_limit_eff = big_lim if ex_limit is None else ex_limit
    off_frags = cfg.off_banner_fragments
    strategy = cfg.strategy
    sp_end_policy = cfg.use_sp_policy == "end"
    is_eager = strategy == "eager_exchange"
    is_direct = strategy == "direct_only"

    max_sp_pull_budget = (max_pulls if free_sp else max(0, max_pulls - free_pulls)) * sp_rate
    sp_thresholds = _compute_sp_thresholds(
        active_offers if sp_end_policy else pick_offers, init_rem_total, max_sp_pull_budget
    )
    n_sp_thresholds = len(sp_thresholds)
    min_offer_cost = min((o.cost for o in active_offers), default=0)
    non_ex_indices = tuple(i for i in range(n_targets) if not (exchangeable[i] and use_points))
    ex_frag_indices = tuple(i for i in frag_indices_asc if exchangeable[i] and use_points)
    all_targets_exchangeable = not non_ex_indices

    all_pick_targets = frozenset(t_i for o in pick_offers for t_i in o.eligible_targets)
    pts_only_mask = tuple(
        (exchangeable[i] and use_points and frag_cost[i] == 0 and i not in all_pick_targets)
        for i in range(n_targets)
    )
    has_pts_only = any(pts_only_mask)
    init_pts_only_rem = sum(init_rem[i] for i in range(n_targets) if pts_only_mask[i]) if has_pts_only else 0

    rng_obj = random.Random(cfg.seed)
    rand = rng_obj.random
    log = math.log
    ceil = math.ceil
    floor = math.floor
    bisect_left = bisect.bisect_left
    bisect_right = bisect.bisect_right

    completed_pulls: list[int] = [0] * cfg.trials if init_rem_total == 0 else []
    sum_pulls_at_stop = 0
    sum_pt_ex = 0
    sum_sp_used = 0
    sum_frag_bought = 0
    sum_free_used = 0
    sum_pts_left = 0.0
    sum_frags_left = 0

    n_offers = len(cfg.sp_offers)
    inf_pull = max_pulls + 1
    check_deadline = _deadline is not None
    has_active_offers = bool(all_specs) and sp_rate > 0.0
    has_pts_flow = any_exchangeable and pts_rate > 0.0

    for trial in range(cfg.trials):
        if check_deadline and (trial & 511) == 0 and time.monotonic() > _deadline:  # type: ignore[operator]
            raise CalculatorError("simulate_gacha timed out")

        if init_rem_total == 0:
            continue

        rem = init_rem[:]
        rem_total = init_rem_total
        ex_rem_total = init_ex_rem_total
        pts_only_rem = init_pts_only_rem
        frag_rem_cap = frag_max[:]
        frags = 0
        max_fr_gain = 0
        pt_ex_used = 0
        pts_spent = 0.0
        sp_used_count = 0
        sp_spent = 0.0
        frag_copies_bought = 0
        offer_used = [0] * n_offers if n_offers else []

        if normal_p <= 0.0:
            next_norm_idx = inf_pull
            next_norm_pull = inf_pull
        elif normal_p >= 1.0:
            next_norm_idx = 0
            next_norm_pull = 1
        else:
            next_norm_idx = int(log(1.0 - rand()) * inv_log_q_normal)
            if has_distinct_guar:
                blk = next_norm_idx // g_minus_1
                next_norm_pull = blk * g_every + (next_norm_idx - blk * g_minus_1) + 1
            else:
                next_norm_pull = next_norm_idx + 1

        if not has_distinct_guar or guar_p <= 0.0:
            next_guar_idx = inf_pull
            next_guar_pull = inf_pull
        elif guar_p >= 1.0:
            next_guar_idx = 0
            next_guar_pull = g_every
        else:
            next_guar_idx = int(log(1.0 - rand()) * inv_log_q_guar)
            next_guar_pull = (next_guar_idx + 1) * g_every

        cur_pull = 0
        finished = False

        if is_direct:
            while cur_pull < max_pulls:
                nxt = next_norm_pull if next_norm_pull <= next_guar_pull else next_guar_pull
                if nxt > max_pulls:
                    cur_pull = max_pulls
                    break
                cur_pull = nxt
                if cur_pull == next_norm_pull:
                    out = normal_out[0] if n_norm_out == 1 else normal_out[bisect_left(normal_cum, rand())]
                    if out >= 0 and rem[out] > 0:
                        rem[out] -= 1
                        rem_total -= 1
                        if rem_total == 0:
                            finished = True
                            break
                    elif out < 0:
                        frags += off_frags
                    else:
                        frags += dupe_frags[out]
                    if normal_p >= 1.0:
                        next_norm_idx += 1
                    else:
                        next_norm_idx += 1 + int(log(1.0 - rand()) * inv_log_q_normal)
                    if has_distinct_guar:
                        blk = next_norm_idx // g_minus_1
                        next_norm_pull = blk * g_every + (next_norm_idx - blk * g_minus_1) + 1
                    else:
                        next_norm_pull = next_norm_idx + 1
                else:
                    out = guar_out[0] if n_guar_out == 1 else guar_out[bisect_left(guar_cum, rand())]
                    if out >= 0 and rem[out] > 0:
                        rem[out] -= 1
                        rem_total -= 1
                        if rem_total == 0:
                            finished = True
                            break
                    elif out < 0:
                        frags += off_frags
                    else:
                        frags += dupe_frags[out]
                    if guar_p >= 1.0:
                        next_guar_idx += 1
                    else:
                        next_guar_idx += 1 + int(log(1.0 - rand()) * inv_log_q_guar)
                    next_guar_pull = (next_guar_idx + 1) * g_every

        elif is_eager:
            next_pt_pull = 0 if has_pts_flow else inf_pull
            next_sp_pull = 0 if has_active_offers else inf_pull
            while cur_pull < max_pulls:
                if next_pt_pull <= cur_pull:
                    if ex_rem_total <= 0 or pt_ex_used >= ex_limit_eff:
                        next_pt_pull = inf_pull
                    else:
                        need_pts_total = pts_spent + ex_cost
                        req_elig = int(need_pts_total) if pts_rate_is_one else ceil((need_pts_total - 1e-12) / pts_rate)
                        cand = req_elig if free_pts else free_pulls + req_elig
                        next_pt_pull = cand if cand > cur_pull else cur_pull + 1

                if next_sp_pull <= cur_pull:
                    min_c = 0
                    for o_idx, _, o_cost, o_lim, o_elig, _, _ in all_specs:
                        if offer_used[o_idx] >= o_lim:
                            continue
                        for t_i in o_elig:
                            if rem[t_i] > 0:
                                if min_c == 0 or o_cost < min_c:
                                    min_c = o_cost
                                break
                    if min_c > 0:
                        next_sp_need = sp_spent + min_c
                        req_elig = int(next_sp_need) if sp_rate_is_one else ceil((next_sp_need - 1e-12) / sp_rate)
                        cand = req_elig if free_sp else free_pulls + req_elig
                        next_sp_pull = cand if cand > cur_pull else cur_pull + 1
                    else:
                        next_sp_pull = inf_pull

                next_hit = next_norm_pull if next_norm_pull <= next_guar_pull else next_guar_pull
                next_mile = next_pt_pull if next_pt_pull <= next_sp_pull else next_sp_pull
                nxt = next_hit if next_hit <= next_mile else next_mile
                if nxt > max_pulls:
                    cur_pull = max_pulls
                    break
                cur_pull = nxt

                frags_changed = False
                if cur_pull == next_norm_pull:
                    out = normal_out[0] if n_norm_out == 1 else normal_out[bisect_left(normal_cum, rand())]
                    if out < 0:
                        if off_frags:
                            frags += off_frags
                            frags_changed = True
                    elif rem[out] > 0:
                        rem[out] -= 1
                        rem_total -= 1
                        if any_exchangeable and exchangeable[out]:
                            ex_rem_total -= 1
                    else:
                        df = dupe_frags[out]
                        if df:
                            frags += df
                            frags_changed = True
                    if normal_p >= 1.0:
                        next_norm_idx += 1
                    else:
                        next_norm_idx += 1 + int(log(1.0 - rand()) * inv_log_q_normal)
                    if has_distinct_guar:
                        blk = next_norm_idx // g_minus_1
                        next_norm_pull = blk * g_every + (next_norm_idx - blk * g_minus_1) + 1
                    else:
                        next_norm_pull = next_norm_idx + 1
                elif cur_pull == next_guar_pull:
                    out = guar_out[0] if n_guar_out == 1 else guar_out[bisect_left(guar_cum, rand())]
                    if out < 0:
                        if off_frags:
                            frags += off_frags
                            frags_changed = True
                    elif rem[out] > 0:
                        rem[out] -= 1
                        rem_total -= 1
                        if any_exchangeable and exchangeable[out]:
                            ex_rem_total -= 1
                    else:
                        df = dupe_frags[out]
                        if df:
                            frags += df
                            frags_changed = True
                    if guar_p >= 1.0:
                        next_guar_idx += 1
                    else:
                        next_guar_idx += 1 + int(log(1.0 - rand()) * inv_log_q_guar)
                    next_guar_pull = (next_guar_idx + 1) * g_every

                if rem_total == 0:
                    finished = True
                    break

                if cur_pull >= next_pt_pull and ex_rem_total > 0:
                    elig_pt = cur_pull if free_pts else (cur_pull - free_pulls if cur_pull > free_pulls else 0)
                    pts_avail = elig_pt * pts_rate - pts_spent
                    while pts_avail + 1e-12 >= ex_cost and pt_ex_used < ex_limit_eff and ex_rem_total > 0:
                        best_t = -1
                        best_r = 0
                        for i in range(n_targets):
                            if exchangeable[i] and rem[i] > best_r:
                                best_r = rem[i]
                                best_t = i
                        if best_t < 0:
                            break
                        rem[best_t] -= 1
                        rem_total -= 1
                        ex_rem_total -= 1
                        pt_ex_used += 1
                        pts_spent += ex_cost
                        pts_avail -= ex_cost
                        next_pt_pull = 0
                        if rem_total == 0:
                            finished = True
                            break
                    if finished:
                        break

                if cur_pull >= next_sp_pull:
                    elig_sp = cur_pull if free_sp else (cur_pull - free_pulls if cur_pull > free_pulls else 0)
                    sp_avail = elig_sp * sp_rate - sp_spent
                    spent_any = True
                    while spent_any and rem_total > 0:
                        spent_any = False
                        for o_idx, o_is_pick, o_cost, o_lim, o_elig, o_out, o_cum in all_specs:
                            while sp_avail + 1e-12 >= o_cost and offer_used[o_idx] < o_lim:
                                if o_is_pick:
                                    best_t = -1
                                    best_r = 0
                                    for t_i in o_elig:
                                        if rem[t_i] > best_r:
                                            best_r = rem[t_i]
                                            best_t = t_i
                                    if best_t < 0:
                                        break
                                    rem[best_t] -= 1
                                    rem_total -= 1
                                    if any_exchangeable and exchangeable[best_t]:
                                        ex_rem_total -= 1
                                else:
                                    need_any = False
                                    for t_i in o_elig:
                                        if rem[t_i] > 0:
                                            need_any = True
                                            break
                                    if not need_any:
                                        break
                                    out = o_out[bisect_left(o_cum, rand())]
                                    if out < 0:
                                        if off_frags:
                                            frags += off_frags
                                            frags_changed = True
                                    elif rem[out] > 0:
                                        rem[out] -= 1
                                        rem_total -= 1
                                        if any_exchangeable and exchangeable[out]:
                                            ex_rem_total -= 1
                                    else:
                                        df = dupe_frags[out]
                                        if df:
                                            frags += df
                                            frags_changed = True
                                offer_used[o_idx] += 1
                                sp_used_count += 1
                                sp_spent += o_cost
                                sp_avail -= o_cost
                                next_sp_pull = 0
                                spent_any = True
                                if rem_total == 0:
                                    finished = True
                                    break
                            if finished:
                                break
                    if finished:
                        break

                if frags_changed and min_frag_cost > 0 and frags >= min_frag_cost:
                    while frags >= min_frag_cost and rem_total > 0:
                        best_t = -1
                        best_r = 0
                        for i in frag_indices_asc:
                            if rem[i] > best_r and frag_rem_cap[i] > 0 and frags >= frag_cost[i]:
                                best_r = rem[i]
                                best_t = i
                        if best_t < 0:
                            break
                        rem[best_t] -= 1
                        rem_total -= 1
                        if any_exchangeable and exchangeable[best_t]:
                            ex_rem_total -= 1
                        frag_rem_cap[best_t] -= 1
                        frags -= frag_cost[best_t]
                        frag_copies_bought += 1
                        if rem_total == 0:
                            finished = True
                            break
                    if finished:
                        break

        else:
            # Non-eager strategies: optimal_finish / no_fragments / no_sp.
            next_pt_pull = 0 if has_pts_flow else inf_pull
            next_sp_pull = 0 if has_active_offers else inf_pull
            cur_avail_ex = 0
            cur_sp_avail = 0.0
            cur_pick_gain = 0

            while cur_pull < max_pulls:
                if next_pt_pull <= cur_pull:
                    if ex_rem_total <= 0 or pt_ex_used >= ex_limit_eff:
                        next_pt_pull = inf_pull
                    else:
                        ex_cap_rem = ex_limit_eff - pt_ex_used
                        if ex_rem_total < ex_cap_rem:
                            ex_cap_rem = ex_rem_total
                        if cur_avail_ex >= ex_cap_rem:
                            next_pt_pull = inf_pull
                        else:
                            need_pts_total = pts_spent + (cur_avail_ex + 1) * ex_cost
                            req_elig = int(need_pts_total) if pts_rate_is_one else ceil((need_pts_total - 1e-12) / pts_rate)
                            cand = req_elig if free_pts else free_pulls + req_elig
                            next_pt_pull = cand if cand > cur_pull else cur_pull + 1

                if next_sp_pull <= cur_pull:
                    best_sp_delta = 0.0
                    if not sp_end_policy and has_rand_offers:
                        for o_idx, o_cost, o_lim, o_elig, _, _ in rand_specs:
                            if offer_used[o_idx] >= o_lim or o_cost <= cur_sp_avail + 1e-12:
                                continue
                            for t_i in o_elig:
                                if rem[t_i] > 0:
                                    if best_sp_delta == 0.0 or o_cost < best_sp_delta:
                                        best_sp_delta = float(o_cost)
                                    break
                    if not sp_end_policy and single_pick is not None:
                        cur_u = int((cur_sp_avail + 1e-12) // single_pick_cost)
                        if cur_u < single_pick_lim:
                            thr = float((cur_u + 1) * single_pick_cost)
                            if best_sp_delta == 0.0 or thr < best_sp_delta:
                                best_sp_delta = thr
                    elif n_sp_thresholds:
                        pos = bisect_right(sp_thresholds, cur_sp_avail + 1e-12)
                        if pos < n_sp_thresholds:
                            thr = float(sp_thresholds[pos])
                            if best_sp_delta == 0.0 or thr < best_sp_delta:
                                best_sp_delta = thr
                        elif min_offer_cost > 0 and sp_end_policy:
                            thr = float((floor((cur_sp_avail + 1e-12) / min_offer_cost) + 1) * min_offer_cost)
                            if best_sp_delta == 0.0 or thr < best_sp_delta:
                                best_sp_delta = thr
                    if best_sp_delta > 0.0:
                        next_sp_need = sp_spent + best_sp_delta
                        req_elig = int(next_sp_need) if sp_rate_is_one else ceil((next_sp_need - 1e-12) / sp_rate)
                        cand = req_elig if free_sp else free_pulls + req_elig
                        next_sp_pull = cand if cand > cur_pull else cur_pull + 1
                    else:
                        next_sp_pull = inf_pull

                next_hit = next_norm_pull if next_norm_pull <= next_guar_pull else next_guar_pull
                next_mile = next_pt_pull if next_pt_pull <= next_sp_pull else next_sp_pull
                nxt = next_hit if next_hit <= next_mile else next_mile
                if nxt > max_pulls:
                    cur_pull = max_pulls
                    break
                cur_pull = nxt

                if cur_pull == next_norm_pull:
                    out = normal_out[0] if n_norm_out == 1 else normal_out[bisect_left(normal_cum, rand())]
                    if out < 0:
                        if off_frags:
                            frags += off_frags
                            if min_frag_cost > 0:
                                g = frags // min_frag_cost
                                max_fr_gain = g if g < frag_total_cap else frag_total_cap
                    elif rem[out] > 0:
                        rem[out] -= 1
                        rem_total -= 1
                        if any_exchangeable and exchangeable[out]:
                            ex_rem_total -= 1
                        if has_pts_only and pts_only_mask[out]:
                            pts_only_rem -= 1
                    else:
                        df = dupe_frags[out]
                        if df:
                            frags += df
                            if min_frag_cost > 0:
                                g = frags // min_frag_cost
                                max_fr_gain = g if g < frag_total_cap else frag_total_cap

                    if normal_p >= 1.0:
                        next_norm_idx += 1
                    else:
                        next_norm_idx += 1 + int(log(1.0 - rand()) * inv_log_q_normal)
                    if has_distinct_guar:
                        blk = next_norm_idx // g_minus_1
                        next_norm_pull = blk * g_every + (next_norm_idx - blk * g_minus_1) + 1
                    else:
                        next_norm_pull = next_norm_idx + 1

                elif cur_pull == next_guar_pull:
                    out = guar_out[0] if n_guar_out == 1 else guar_out[bisect_left(guar_cum, rand())]
                    if out < 0:
                        if off_frags:
                            frags += off_frags
                            if min_frag_cost > 0:
                                g = frags // min_frag_cost
                                max_fr_gain = g if g < frag_total_cap else frag_total_cap
                    elif rem[out] > 0:
                        rem[out] -= 1
                        rem_total -= 1
                        if any_exchangeable and exchangeable[out]:
                            ex_rem_total -= 1
                        if has_pts_only and pts_only_mask[out]:
                            pts_only_rem -= 1
                    else:
                        df = dupe_frags[out]
                        if df:
                            frags += df
                            if min_frag_cost > 0:
                                g = frags // min_frag_cost
                                max_fr_gain = g if g < frag_total_cap else frag_total_cap

                    if guar_p >= 1.0:
                        next_guar_idx += 1
                    else:
                        next_guar_idx += 1 + int(log(1.0 - rand()) * inv_log_q_guar)
                    next_guar_pull = (next_guar_idx + 1) * g_every

                if rem_total == 0:
                    finished = True
                    break

                # Refresh cached point exchanges only when crossing next_pt_pull.
                if cur_pull >= next_pt_pull:
                    elig_pt = cur_pull if free_pts else (cur_pull - free_pulls if cur_pull > free_pulls else 0)
                    cur_avail_ex = int((elig_pt * pts_rate - pts_spent + 1e-12) // ex_cost)
                    rem_lim = ex_limit_eff - pt_ex_used
                    if cur_avail_ex > rem_lim:
                        cur_avail_ex = rem_lim

                # Refresh cached SP availability only when crossing next_sp_pull.
                sp_crossed = cur_pull >= next_sp_pull
                if sp_crossed:
                    elig_sp = cur_pull if free_sp else (cur_pull - free_pulls if cur_pull > free_pulls else 0)
                    cur_sp_avail = elig_sp * sp_rate - sp_spent
                    if has_pick_offers and cur_sp_avail + 1e-12 >= min_pick_cost:
                        pg = int((cur_sp_avail + 1e-12) // min_pick_cost)
                        cur_pick_gain = pg if pg < pick_limit_total else pick_limit_total
                    else:
                        cur_pick_gain = 0

                avail_ex = cur_avail_ex if cur_avail_ex <= ex_rem_total else ex_rem_total

                # Instant O(1) finish when banner points alone cover all remaining copies.
                if all_targets_exchangeable and rem_total <= avail_ex:
                    pt_ex_used += rem_total
                    pts_spent += rem_total * ex_cost
                    rem_total = 0
                    finished = True
                    break

                if pts_only_rem <= avail_ex and rem_total <= avail_ex + max_fr_gain + cur_pick_gain:
                    ok, pt_u, sp_u, sp_c, fr_u, fr_s = _solve_deterministic_finish(
                        rem, avail_ex, frags, frag_rem_cap, cur_sp_avail, offer_used,
                        pick_specs, single_pick, min_pick_cost, n_targets, exchangeable,
                        use_points, all_targets_exchangeable, non_ex_indices, ex_frag_indices, frag_cost, min_frag_cost,
                    )
                    if ok:
                        pt_ex_used += pt_u
                        pts_spent += pt_u * ex_cost
                        sp_used_count += sp_u
                        sp_spent += sp_c
                        frags -= fr_s
                        frag_copies_bought += fr_u
                        rem_total = 0
                        finished = True
                        break

                if has_rand_offers and (sp_crossed or sp_end_policy) and cur_sp_avail + 1e-12 >= min_rand_cost:
                    if not sp_end_policy:
                        rolled = True
                        while rolled and not finished:
                            rolled = False
                            for o_idx, o_cost, o_lim, o_elig, o_out, o_cum in rand_specs:
                                while cur_sp_avail + 1e-12 >= o_cost and offer_used[o_idx] < o_lim:
                                    need_any = False
                                    for t_i in o_elig:
                                        if rem[t_i] > 0:
                                            need_any = True
                                            break
                                    if not need_any:
                                        break
                                    out = o_out[bisect_left(o_cum, rand())]
                                    offer_used[o_idx] += 1
                                    sp_used_count += 1
                                    sp_spent += o_cost
                                    cur_sp_avail -= o_cost
                                    next_sp_pull = 0
                                    rolled = True
                                    if out < 0:
                                        if off_frags:
                                            frags += off_frags
                                            if min_frag_cost > 0:
                                                g = frags // min_frag_cost
                                                max_fr_gain = g if g < frag_total_cap else frag_total_cap
                                    elif rem[out] > 0:
                                        rem[out] -= 1
                                        rem_total -= 1
                                        if any_exchangeable and exchangeable[out]:
                                            ex_rem_total -= 1
                                        if has_pts_only and pts_only_mask[out]:
                                            pts_only_rem -= 1
                                    else:
                                        df = dupe_frags[out]
                                        if df:
                                            frags += df
                                            if min_frag_cost > 0:
                                                g = frags // min_frag_cost
                                                max_fr_gain = g if g < frag_total_cap else frag_total_cap
                                    if rem_total == 0:
                                        finished = True
                                        break
                                    if has_pick_offers and cur_sp_avail + 1e-12 >= min_pick_cost:
                                        pg = int((cur_sp_avail + 1e-12) // min_pick_cost)
                                        cur_pick_gain = pg if pg < pick_limit_total else pick_limit_total
                                    else:
                                        cur_pick_gain = 0
                                    avail_ex = cur_avail_ex if cur_avail_ex <= ex_rem_total else ex_rem_total
                                    if all_targets_exchangeable and rem_total <= avail_ex:
                                        pt_ex_used += rem_total
                                        pts_spent += rem_total * ex_cost
                                        rem_total = 0
                                        finished = True
                                        break
                                    if pts_only_rem <= avail_ex and rem_total <= avail_ex + max_fr_gain + cur_pick_gain:
                                        ok, pt_u, sp_u, sp_c, fr_u, fr_s = _solve_deterministic_finish(
                                            rem, avail_ex, frags, frag_rem_cap, cur_sp_avail, offer_used,
                                            pick_specs, single_pick, min_pick_cost, n_targets, exchangeable,
                                            use_points, all_targets_exchangeable, non_ex_indices, ex_frag_indices,
                                            frag_cost, min_frag_cost,
                                        )
                                        if ok:
                                            pt_ex_used += pt_u
                                            pts_spent += pt_u * ex_cost
                                            sp_used_count += sp_u
                                            sp_spent += sp_c
                                            frags -= fr_s
                                            frag_copies_bought += fr_u
                                            rem_total = 0
                                            finished = True
                                            break
                                if finished:
                                    break
                        if finished:
                            break
                    else:
                        while not finished:
                            spec = _can_potentially_finish_with_random_sp(
                                rem, avail_ex, frags, frag_rem_cap, cur_sp_avail, offer_used,
                                rand_specs, min_rand_cost, pick_specs, single_pick, min_pick_cost,
                                n_targets, exchangeable, use_points, all_targets_exchangeable,
                                non_ex_indices, ex_frag_indices, frag_cost, min_frag_cost,
                            )
                            if spec is None:
                                break
                            o_idx, o_cost, _, _, o_out, o_cum = spec
                            out = o_out[bisect_left(o_cum, rand())]
                            offer_used[o_idx] += 1
                            sp_used_count += 1
                            sp_spent += o_cost
                            cur_sp_avail -= o_cost
                            next_sp_pull = 0
                            if out < 0:
                                if off_frags:
                                    frags += off_frags
                                    if min_frag_cost > 0:
                                        g = frags // min_frag_cost
                                        max_fr_gain = g if g < frag_total_cap else frag_total_cap
                            elif rem[out] > 0:
                                rem[out] -= 1
                                rem_total -= 1
                                if any_exchangeable and exchangeable[out]:
                                    ex_rem_total -= 1
                                if has_pts_only and pts_only_mask[out]:
                                    pts_only_rem -= 1
                            else:
                                df = dupe_frags[out]
                                if df:
                                    frags += df
                                    if min_frag_cost > 0:
                                        g = frags // min_frag_cost
                                        max_fr_gain = g if g < frag_total_cap else frag_total_cap
                            if rem_total == 0:
                                finished = True
                                break
                            if has_pick_offers and cur_sp_avail + 1e-12 >= min_pick_cost:
                                pg = int((cur_sp_avail + 1e-12) // min_pick_cost)
                                cur_pick_gain = pg if pg < pick_limit_total else pick_limit_total
                            else:
                                cur_pick_gain = 0
                            avail_ex = cur_avail_ex if cur_avail_ex <= ex_rem_total else ex_rem_total
                            if all_targets_exchangeable and rem_total <= avail_ex:
                                pt_ex_used += rem_total
                                pts_spent += rem_total * ex_cost
                                rem_total = 0
                                finished = True
                                break
                            if pts_only_rem <= avail_ex and rem_total <= avail_ex + max_fr_gain + cur_pick_gain:
                                ok, pt_u, sp_u, sp_c, fr_u, fr_s = _solve_deterministic_finish(
                                    rem, avail_ex, frags, frag_rem_cap, cur_sp_avail, offer_used,
                                    pick_specs, single_pick, min_pick_cost, n_targets, exchangeable,
                                    use_points, all_targets_exchangeable, non_ex_indices, ex_frag_indices,
                                    frag_cost, min_frag_cost,
                                )
                                if ok:
                                    pt_ex_used += pt_u
                                    pts_spent += pt_u * ex_cost
                                    sp_used_count += sp_u
                                    sp_spent += sp_c
                                    frags -= fr_s
                                    frag_copies_bought += fr_u
                                    rem_total = 0
                                    finished = True
                                    break
                        if finished:
                            break

        if finished:
            completed_pulls.append(cur_pull)
        sum_pulls_at_stop += cur_pull
        free_used = cur_pull if cur_pull < free_pulls else free_pulls
        paid = cur_pull - free_used

        elig_pt_end = cur_pull if free_pts else paid
        raw_pts_left = elig_pt_end * pts_rate - pts_spent
        pts_left = raw_pts_left if raw_pts_left > 0.0 else 0.0

        sum_pt_ex += pt_ex_used
        sum_sp_used += sp_used_count
        sum_frag_bought += frag_copies_bought
        sum_free_used += free_used
        sum_pts_left += pts_left
        sum_frags_left += frags

    completed_pulls.sort()
    paid_completed = [max(0, pulls - free_pulls) for pulls in completed_pulls]
    completed_trials = len(completed_pulls)
    inv_t = 1.0 / cfg.trials
    paid_stats = _completion_stats(paid_completed, cfg.trials, full=False)
    paid_at_stop = (sum_pulls_at_stop - sum_free_used) * inv_t
    spend_within_cap = {
        "mean_total_pulls": round(sum_pulls_at_stop * inv_t, 4),
        "mean_paid_pulls": round(paid_at_stop, 4),
    }
    result: dict[str, Any] = {
        "trials": cfg.trials,
        "seed": cfg.seed,
        "strategy": cfg.strategy,
        "max_pulls": cfg.max_pulls,
        "completed_trials": completed_trials,
        "completion_rate": round(completed_trials * inv_t, 6),
        "capped_rate": round((cfg.trials - completed_trials) * inv_t, 6),
        "total_pulls": _completion_stats(completed_pulls, cfg.trials, full=True),
        "paid_pulls": paid_stats,
        "spend_within_cap": spend_within_cap,
    }
    if cfg.stars_per_pull > 0:
        s = cfg.stars_per_pull
        spend_within_cap["mean_paid_stars"] = round(paid_at_stop * s, 2)
        result["paid_stars"] = {
            "mean": spend_within_cap["mean_paid_stars"] if completed_trials == cfg.trials else None,
            **{
                key: round(value * s, 2) if (value := paid_stats[key]) is not None else None
                for key in ("p50", "p90", "p95")
            },
        }
    result["avg_used"] = {
        "point_exchanges": round(sum_pt_ex * inv_t, 4),
        "sp_offers_used": round(sum_sp_used * inv_t, 4),
        "fragment_copies_bought": round(sum_frag_bought * inv_t, 4),
        "free_pulls_used": round(sum_free_used * inv_t, 4),
        "points_leftover": round(sum_pts_left * inv_t, 4),
        "fragments_leftover": round(sum_frags_left * inv_t, 4),
    }
    return result


# ---------------------------------------------------------------------------
# Strict AST Validator & Tree-Walking Evaluator
# ---------------------------------------------------------------------------


class _BreakSignal(BaseException):
    pass


class _ContinueSignal(BaseException):
    pass


class _ReturnSignal(BaseException):
    def __init__(self, value: Any) -> None:
        self.value = value


class _SafeNamespace:
    __slots__ = ("_label", "_members")

    def __init__(self, label: str, members: dict[str, Any]) -> None:
        self._label = label
        self._members = members

    def lookup(self, attr: str) -> Any:
        if attr.startswith("_") or attr not in self._members:
            raise CalculatorError(f"disallowed attribute {self._label}.{attr}")
        return self._members[attr]


class _Scope:
    __slots__ = ("bindings", "parent", "local_names")

    def __init__(
        self,
        parent: _Scope | None = None,
        local_names: frozenset[str] | None = None,
    ) -> None:
        self.bindings: dict[str, Any] = {}
        self.parent = parent
        self.local_names = local_names

    def get(self, name: str) -> Any:
        if name in self.bindings:
            return self.bindings[name]
        if self.local_names is not None and name in self.local_names:
            raise CalculatorError(f"local variable '{name}' referenced before assignment")
        cur = self.parent
        while cur is not None:
            if name in cur.bindings:
                return cur.bindings[name]
            if cur.local_names is not None and name in cur.local_names:
                raise CalculatorError(f"free variable '{name}' referenced before assignment")
            cur = cur.parent
        raise CalculatorError(f"name '{name}' is not defined")

    def set(self, name: str, value: Any) -> None:
        self.bindings[name] = value

    def delete(self, name: str) -> None:
        if name not in self.bindings:
            raise CalculatorError(f"name '{name}' is not defined in current scope")
        del self.bindings[name]


class _UserFunction:
    __slots__ = ("name", "args_node", "body", "is_expr", "closure", "defaults", "kw_defaults", "local_names")

    def __init__(
        self,
        name: str,
        args_node: ast.arguments,
        body: Any,
        is_expr: bool,
        closure: _Scope,
        defaults: tuple[Any, ...],
        kw_defaults: tuple[Any, ...],
        local_names: frozenset[str],
    ) -> None:
        self.name = name
        self.args_node = args_node
        self.body = body
        self.is_expr = is_expr
        self.closure = closure
        self.defaults = defaults
        self.kw_defaults = kw_defaults
        self.local_names = local_names


_UNSET = object()


def _collect_target_names(node: ast.AST, out: set[str]) -> None:
    if isinstance(node, ast.Name):
        out.add(node.id)
    elif isinstance(node, (ast.Tuple, ast.List)):
        for elt in node.elts:
            _collect_target_names(elt, out)
    elif isinstance(node, ast.Starred):
        _collect_target_names(node.value, out)


def _collect_local_names(stmts: Sequence[ast.stmt], args: ast.arguments) -> frozenset[str]:
    names: set[str] = set()
    for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs):
        names.add(arg.arg)
    if args.vararg is not None:
        names.add(args.vararg.arg)
    if args.kwarg is not None:
        names.add(args.kwarg.arg)

    def _walk_stmt(s: ast.stmt) -> None:
        if isinstance(s, ast.Assign):
            for t in s.targets:
                _collect_target_names(t, names)
        elif isinstance(s, ast.AugAssign):
            _collect_target_names(s.target, names)
        elif isinstance(s, ast.AnnAssign):
            _collect_target_names(s.target, names)
        elif isinstance(s, ast.FunctionDef):
            names.add(s.name)
            return  # Do not descend into nested function body.
        elif isinstance(s, ast.For):
            _collect_target_names(s.target, names)
            for child in s.body:
                _walk_stmt(child)
            for child in s.orelse:
                _walk_stmt(child)
        elif isinstance(s, (ast.If, ast.While)):
            for child in s.body:
                _walk_stmt(child)
            for child in s.orelse:
                _walk_stmt(child)
        elif isinstance(s, ast.Delete):
            for t in s.targets:
                if isinstance(t, ast.Name):
                    names.add(t.id)

    for stmt in stmts:
        _walk_stmt(stmt)
    return frozenset(names)


_ALLOWED_BINOPS = (
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow,
    ast.BitAnd, ast.BitOr, ast.BitXor, ast.LShift, ast.RShift,
)
_ALLOWED_UNARYOPS = (ast.UAdd, ast.USub, ast.Not, ast.Invert)
_ALLOWED_BOOLOPS = (ast.And, ast.Or)
_ALLOWED_CMPOPS = (
    ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Is, ast.IsNot, ast.In, ast.NotIn,
)


def _check_identifier(name: str, *, kind: str) -> None:
    if name.startswith("__") or (len(name) >= 2 and name.endswith("__")):
        raise CalculatorError(f"disallowed dunder {kind}: {name}")


def _validate_assign_target(node: ast.AST, depth: int) -> None:
    if depth > MAX_AST_DEPTH:
        raise CalculatorError("expression nesting exceeds limit")
    if isinstance(node, ast.Name):
        _check_identifier(node.id, kind="name")
    elif isinstance(node, ast.Subscript):
        _validate_node(node.value, depth + 1, in_loop=False, in_func=False)
        _validate_node(node.slice, depth + 1, in_loop=False, in_func=False)
    elif isinstance(node, (ast.Tuple, ast.List)):
        starred_seen = False
        for elt in node.elts:
            if isinstance(elt, ast.Starred):
                if starred_seen:
                    raise CalculatorError("multiple starred targets in assignment")
                starred_seen = True
                _validate_assign_target(elt.value, depth + 1)
            else:
                _validate_assign_target(elt, depth + 1)
    else:
        raise CalculatorError(f"disallowed assignment target: {type(node).__name__}")


def _validate_arguments(args: ast.arguments, depth: int) -> None:
    for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs):
        _check_identifier(arg.arg, kind="parameter")
    if args.vararg is not None:
        _check_identifier(args.vararg.arg, kind="parameter")
    if args.kwarg is not None:
        _check_identifier(args.kwarg.arg, kind="parameter")
    for default in args.defaults:
        _validate_node(default, depth + 1, in_loop=False, in_func=False)
    for kw_default in args.kw_defaults:
        if kw_default is not None:
            _validate_node(kw_default, depth + 1, in_loop=False, in_func=False)


def _validate_node(node: ast.AST, depth: int, *, in_loop: bool, in_func: bool) -> None:
    if depth > MAX_AST_DEPTH:
        raise CalculatorError("AST nesting depth exceeds limit")

    if isinstance(node, ast.Module):
        for stmt in node.body:
            _validate_node(stmt, depth + 1, in_loop=False, in_func=False)
        return

    if isinstance(node, ast.Expr):
        _validate_node(node.value, depth + 1, in_loop=in_loop, in_func=in_func)
    elif isinstance(node, ast.Assign):
        for target in node.targets:
            _validate_assign_target(target, depth + 1)
        _validate_node(node.value, depth + 1, in_loop=in_loop, in_func=in_func)
    elif isinstance(node, ast.AugAssign):
        if not isinstance(node.target, (ast.Name, ast.Subscript)):
            raise CalculatorError(f"disallowed augmented assignment target: {type(node.target).__name__}")
        _validate_assign_target(node.target, depth + 1)
        if not isinstance(node.op, _ALLOWED_BINOPS):
            raise CalculatorError(f"disallowed operator: {type(node.op).__name__}")
        _validate_node(node.value, depth + 1, in_loop=in_loop, in_func=in_func)
    elif isinstance(node, ast.AnnAssign):
        if not isinstance(node.target, ast.Name):
            raise CalculatorError("disallowed annotated assignment target")
        _check_identifier(node.target.id, kind="name")
        if node.value is not None:
            _validate_node(node.value, depth + 1, in_loop=in_loop, in_func=in_func)
    elif isinstance(node, ast.Delete):
        for target in node.targets:
            if isinstance(target, ast.Name):
                _check_identifier(target.id, kind="name")
            elif isinstance(target, ast.Subscript):
                _validate_node(target.value, depth + 1, in_loop=in_loop, in_func=in_func)
                _validate_node(target.slice, depth + 1, in_loop=in_loop, in_func=in_func)
            else:
                raise CalculatorError(f"disallowed delete target: {type(target).__name__}")
    elif isinstance(node, ast.If):
        _validate_node(node.test, depth + 1, in_loop=in_loop, in_func=in_func)
        for s in node.body:
            _validate_node(s, depth + 1, in_loop=in_loop, in_func=in_func)
        for s in node.orelse:
            _validate_node(s, depth + 1, in_loop=in_loop, in_func=in_func)
    elif isinstance(node, ast.For):
        _validate_assign_target(node.target, depth + 1)
        _validate_node(node.iter, depth + 1, in_loop=in_loop, in_func=in_func)
        for s in node.body:
            _validate_node(s, depth + 1, in_loop=True, in_func=in_func)
        for s in node.orelse:
            _validate_node(s, depth + 1, in_loop=in_loop, in_func=in_func)
    elif isinstance(node, ast.While):
        _validate_node(node.test, depth + 1, in_loop=in_loop, in_func=in_func)
        for s in node.body:
            _validate_node(s, depth + 1, in_loop=True, in_func=in_func)
        for s in node.orelse:
            _validate_node(s, depth + 1, in_loop=in_loop, in_func=in_func)
    elif isinstance(node, (ast.Break, ast.Continue)):
        if not in_loop:
            raise CalculatorError(f"'{type(node).__name__.lower()}' outside loop")
    elif isinstance(node, ast.Pass):
        return
    elif isinstance(node, ast.FunctionDef):
        if node.decorator_list:
            raise CalculatorError("decorators are not allowed")
        _check_identifier(node.name, kind="function name")
        _validate_arguments(node.args, depth + 1)
        for s in node.body:
            _validate_node(s, depth + 1, in_loop=False, in_func=True)
    elif isinstance(node, ast.Return):
        if not in_func:
            raise CalculatorError("'return' outside function")
        if node.value is not None:
            _validate_node(node.value, depth + 1, in_loop=in_loop, in_func=in_func)
    elif isinstance(node, ast.Constant):
        if not isinstance(node.value, _JSON_PRIMITIVES):
            raise CalculatorError(f"disallowed literal type: {type(node.value).__name__}")
        if isinstance(node.value, int) and not isinstance(node.value, bool):
            if node.value.bit_length() > MAX_ARITH_INT_BITS:
                raise CalculatorError("integer literal exceeds bit-length limit")
        if isinstance(node.value, str) and len(node.value) > MAX_STR_LEN:
            raise CalculatorError("string literal exceeds length limit")
    elif isinstance(node, ast.Name):
        _check_identifier(node.id, kind="name")
    elif isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        if len(node.elts) > MAX_COLLECTION_SIZE:
            raise CalculatorError("collection literal exceeds size limit")
        for elt in node.elts:
            if isinstance(elt, ast.Starred):
                _validate_node(elt.value, depth + 1, in_loop=in_loop, in_func=in_func)
            else:
                _validate_node(elt, depth + 1, in_loop=in_loop, in_func=in_func)
    elif isinstance(node, ast.Dict):
        if len(node.keys) > MAX_COLLECTION_SIZE:
            raise CalculatorError("dict literal exceeds size limit")
        for k, v in zip(node.keys, node.values):
            if k is not None:
                _validate_node(k, depth + 1, in_loop=in_loop, in_func=in_func)
            _validate_node(v, depth + 1, in_loop=in_loop, in_func=in_func)
    elif isinstance(node, ast.JoinedStr):
        for v in node.values:
            _validate_node(v, depth + 1, in_loop=in_loop, in_func=in_func)
    elif isinstance(node, ast.FormattedValue):
        _validate_node(node.value, depth + 1, in_loop=in_loop, in_func=in_func)
        if node.format_spec is not None:
            _validate_node(node.format_spec, depth + 1, in_loop=in_loop, in_func=in_func)
    elif isinstance(node, ast.Subscript):
        _validate_node(node.value, depth + 1, in_loop=in_loop, in_func=in_func)
        _validate_node(node.slice, depth + 1, in_loop=in_loop, in_func=in_func)
    elif isinstance(node, ast.Slice):
        if node.lower is not None:
            _validate_node(node.lower, depth + 1, in_loop=in_loop, in_func=in_func)
        if node.upper is not None:
            _validate_node(node.upper, depth + 1, in_loop=in_loop, in_func=in_func)
        if node.step is not None:
            _validate_node(node.step, depth + 1, in_loop=in_loop, in_func=in_func)
    elif isinstance(node, ast.BinOp):
        if not isinstance(node.op, _ALLOWED_BINOPS):
            raise CalculatorError(f"disallowed binary operator: {type(node.op).__name__}")
        _validate_node(node.left, depth + 1, in_loop=in_loop, in_func=in_func)
        _validate_node(node.right, depth + 1, in_loop=in_loop, in_func=in_func)
    elif isinstance(node, ast.UnaryOp):
        if not isinstance(node.op, _ALLOWED_UNARYOPS):
            raise CalculatorError(f"disallowed unary operator: {type(node.op).__name__}")
        _validate_node(node.operand, depth + 1, in_loop=in_loop, in_func=in_func)
    elif isinstance(node, ast.BoolOp):
        if not isinstance(node.op, _ALLOWED_BOOLOPS):
            raise CalculatorError(f"disallowed boolean operator: {type(node.op).__name__}")
        for v in node.values:
            _validate_node(v, depth + 1, in_loop=in_loop, in_func=in_func)
    elif isinstance(node, ast.Compare):
        _validate_node(node.left, depth + 1, in_loop=in_loop, in_func=in_func)
        for op in node.ops:
            if not isinstance(op, _ALLOWED_CMPOPS):
                raise CalculatorError(f"disallowed comparison operator: {type(op).__name__}")
        for comp in node.comparators:
            _validate_node(comp, depth + 1, in_loop=in_loop, in_func=in_func)
    elif isinstance(node, ast.IfExp):
        _validate_node(node.test, depth + 1, in_loop=in_loop, in_func=in_func)
        _validate_node(node.body, depth + 1, in_loop=in_loop, in_func=in_func)
        _validate_node(node.orelse, depth + 1, in_loop=in_loop, in_func=in_func)
    elif isinstance(node, ast.Call):
        _validate_node(node.func, depth + 1, in_loop=in_loop, in_func=in_func)
        for arg in node.args:
            if isinstance(arg, ast.Starred):
                _validate_node(arg.value, depth + 1, in_loop=in_loop, in_func=in_func)
            else:
                _validate_node(arg, depth + 1, in_loop=in_loop, in_func=in_func)
        for kw in node.keywords:
            if kw.arg is not None:
                _check_identifier(kw.arg, kind="keyword argument")
            _validate_node(kw.value, depth + 1, in_loop=in_loop, in_func=in_func)
    elif isinstance(node, ast.Attribute):
        if node.attr.startswith("_"):
            raise CalculatorError(f"disallowed attribute access: '.{node.attr}'")
        _validate_node(node.value, depth + 1, in_loop=in_loop, in_func=in_func)
    elif isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
        _validate_node(node.elt, depth + 1, in_loop=in_loop, in_func=in_func)
        for gen in node.generators:
            if gen.is_async:
                raise CalculatorError("async comprehensions are not allowed")
            _validate_assign_target(gen.target, depth + 1)
            _validate_node(gen.iter, depth + 1, in_loop=in_loop, in_func=in_func)
            for cond in gen.ifs:
                _validate_node(cond, depth + 1, in_loop=in_loop, in_func=in_func)
    elif isinstance(node, ast.DictComp):
        _validate_node(node.key, depth + 1, in_loop=in_loop, in_func=in_func)
        _validate_node(node.value, depth + 1, in_loop=in_loop, in_func=in_func)
        for gen in node.generators:
            if gen.is_async:
                raise CalculatorError("async comprehensions are not allowed")
            _validate_assign_target(gen.target, depth + 1)
            _validate_node(gen.iter, depth + 1, in_loop=in_loop, in_func=in_func)
            for cond in gen.ifs:
                _validate_node(cond, depth + 1, in_loop=in_loop, in_func=in_func)
    elif isinstance(node, ast.Lambda):
        _validate_arguments(node.args, depth + 1)
        _validate_node(node.body, depth + 1, in_loop=False, in_func=False)
    else:
        raise CalculatorError(f"disallowed syntax: {type(node).__name__}")


def _check_format_spec(spec: str) -> None:
    if len(spec) > 40:
        raise CalculatorError("format specifier too long")
    num = 0
    for ch in spec:
        if "0" <= ch <= "9":
            num = num * 10 + (ord(ch) - 48)
            if num > MAX_FORMAT_WIDTH:
                raise CalculatorError(f"format specifier width/precision exceeds {MAX_FORMAT_WIDTH}")
        else:
            num = 0


def _check_int_result(val: Any, *, max_bits: int = MAX_ARITH_INT_BITS) -> Any:
    if isinstance(val, int) and not isinstance(val, bool) and val.bit_length() > max_bits:
        raise CalculatorError(f"integer exceeds bit-length limit ({max_bits} bits)")
    return val


def _bounded_pow(left: Any, right: Any) -> Any:
    if isinstance(left, int) and not isinstance(left, bool) and isinstance(right, int) and not isinstance(right, bool):
        if right >= 0:
            if right == 0:
                return 1
            if left in (-1, 0, 1):
                return left ** right
            abs_left = abs(left)
            if right >= MAX_INT_BITS or abs_left.bit_length() > MAX_INT_BITS:
                raise CalculatorError(f"exponentiation exceeds MAX_INT_BITS ({MAX_INT_BITS})")
            if right * math.log2(abs_left) >= MAX_INT_BITS + 1:
                raise CalculatorError(f"exponentiation exceeds MAX_INT_BITS ({MAX_INT_BITS})")
            res = left ** right
            if res.bit_length() > MAX_INT_BITS:
                raise CalculatorError(f"exponentiation exceeds MAX_INT_BITS ({MAX_INT_BITS})")
            return res
        # Negative exponent returns float.
        try:
            res_f = left ** right
        except (OverflowError, ZeroDivisionError) as exc:
            raise CalculatorError(str(exc)) from None
        return res_f

    if isinstance(left, Fraction) and isinstance(right, int) and not isinstance(right, bool):
        exp = abs(right)
        max_b = max(abs(left.numerator).bit_length(), abs(left.denominator).bit_length())
        if exp > MAX_INT_BITS or max_b * exp > MAX_INT_BITS:
            raise CalculatorError(f"Fraction exponentiation exceeds MAX_INT_BITS ({MAX_INT_BITS})")
        try:
            return left ** right
        except ZeroDivisionError as exc:
            raise CalculatorError(str(exc)) from None

    if isinstance(left, Decimal) or isinstance(right, Decimal):
        try:
            return left ** right
        except (DecimalException, ValueError, TypeError, OverflowError) as exc:
            raise CalculatorError(str(exc)) from None

    try:
        res_any = left ** right
    except (OverflowError, ZeroDivisionError, ValueError, TypeError) as exc:
        raise CalculatorError(str(exc)) from None
    if isinstance(res_any, complex):
        raise CalculatorError("complex results are not supported")
    return res_any


def _bounded_lshift(left: Any, right: Any) -> int:
    li = _as_int(left, "left shift operand")
    ri = _as_int(right, "shift count")
    if ri < 0:
        raise CalculatorError("negative shift count")
    if li == 0:
        return 0
    if ri > MAX_INT_BITS or li.bit_length() + ri > MAX_INT_BITS:
        raise CalculatorError(f"left shift exceeds MAX_INT_BITS ({MAX_INT_BITS})")
    res = li << ri
    if res.bit_length() > MAX_INT_BITS:
        raise CalculatorError(f"left shift exceeds MAX_INT_BITS ({MAX_INT_BITS})")
    return res


def _bounded_mult(left: Any, right: Any) -> Any:
    # Sequence repetition guard before allocation.
    if isinstance(left, (list, tuple)) and isinstance(right, int) and not isinstance(right, bool):
        if right > 0 and len(left) * right > MAX_COLLECTION_SIZE:
            raise CalculatorError(f"sequence allocation exceeds MAX_COLLECTION_SIZE ({MAX_COLLECTION_SIZE})")
        return left * right
    if isinstance(right, (list, tuple)) and isinstance(left, int) and not isinstance(left, bool):
        if left > 0 and len(right) * left > MAX_COLLECTION_SIZE:
            raise CalculatorError(f"sequence allocation exceeds MAX_COLLECTION_SIZE ({MAX_COLLECTION_SIZE})")
        return left * right
    if isinstance(left, str) and isinstance(right, int) and not isinstance(right, bool):
        if right > 0 and len(left) * right > MAX_STR_LEN:
            raise CalculatorError(f"string allocation exceeds MAX_STR_LEN ({MAX_STR_LEN})")
        return left * right
    if isinstance(right, str) and isinstance(left, int) and not isinstance(left, bool):
        if left > 0 and len(right) * left > MAX_STR_LEN:
            raise CalculatorError(f"string allocation exceeds MAX_STR_LEN ({MAX_STR_LEN})")
        return left * right
    if isinstance(left, int) and not isinstance(left, bool) and isinstance(right, int) and not isinstance(right, bool):
        if left != 0 and right != 0 and left.bit_length() + right.bit_length() - 1 > MAX_ARITH_INT_BITS:
            raise CalculatorError(f"integer multiplication exceeds {MAX_ARITH_INT_BITS} bits")
    try:
        return _check_int_result(left * right)
    except (OverflowError, TypeError, ValueError, DecimalException) as exc:
        raise CalculatorError(str(exc)) from None


def _bounded_add(left: Any, right: Any) -> Any:
    if isinstance(left, (list, tuple)) and type(left) is type(right):
        if len(left) + len(right) > MAX_COLLECTION_SIZE:
            raise CalculatorError(f"sequence exceeds MAX_COLLECTION_SIZE ({MAX_COLLECTION_SIZE})")
        return left + right
    if isinstance(left, str) and isinstance(right, str):
        if len(left) + len(right) > MAX_STR_LEN:
            raise CalculatorError(f"string exceeds MAX_STR_LEN ({MAX_STR_LEN})")
        return left + right
    try:
        return _check_int_result(left + right)
    except (OverflowError, TypeError, ValueError, DecimalException) as exc:
        raise CalculatorError(str(exc)) from None


def _apply_binop(op: ast.operator, left: Any, right: Any) -> Any:
    if isinstance(op, ast.Add):
        return _bounded_add(left, right)
    if isinstance(op, ast.Mult):
        return _bounded_mult(left, right)
    if isinstance(op, ast.Pow):
        return _bounded_pow(left, right)
    if isinstance(op, ast.LShift):
        return _bounded_lshift(left, right)
    try:
        if isinstance(op, ast.Sub):
            return _check_int_result(left - right)
        if isinstance(op, ast.Div):
            return left / right
        if isinstance(op, ast.FloorDiv):
            return _check_int_result(left // right)
        if isinstance(op, ast.Mod):
            if isinstance(left, str):
                raise CalculatorError("string '%' formatting is not allowed; use f-strings")
            return _check_int_result(left % right)
        if isinstance(op, ast.BitAnd):
            return _check_int_result(left & right)
        if isinstance(op, ast.BitOr):
            if isinstance(left, dict) and isinstance(right, dict):
                if len(left) + len(right) > MAX_COLLECTION_SIZE:
                    raise CalculatorError(f"dict exceeds MAX_COLLECTION_SIZE ({MAX_COLLECTION_SIZE})")
            elif isinstance(left, set) and isinstance(right, set):
                if len(left) + len(right) > MAX_COLLECTION_SIZE:
                    raise CalculatorError(f"set exceeds MAX_COLLECTION_SIZE ({MAX_COLLECTION_SIZE})")
            return _check_int_result(left | right)
        if isinstance(op, ast.BitXor):
            return _check_int_result(left ^ right)
        if isinstance(op, ast.RShift):
            li = _as_int(left, "right shift operand")
            ri = _as_int(right, "shift count")
            if ri < 0:
                raise CalculatorError("negative shift count")
            return li >> ri
    except (ZeroDivisionError, OverflowError, ValueError, TypeError, DecimalException) as exc:
        raise CalculatorError(str(exc)) from None
    raise CalculatorError(f"unsupported binary operator: {type(op).__name__}")


def _apply_compare(op: ast.cmpop, left: Any, right: Any) -> bool:
    try:
        if isinstance(op, ast.Eq):
            return bool(left == right)
        if isinstance(op, ast.NotEq):
            return bool(left != right)
        if isinstance(op, ast.Lt):
            return bool(left < right)
        if isinstance(op, ast.LtE):
            return bool(left <= right)
        if isinstance(op, ast.Gt):
            return bool(left > right)
        if isinstance(op, ast.GtE):
            return bool(left >= right)
        if isinstance(op, ast.Is):
            return left is right
        if isinstance(op, ast.IsNot):
            return left is not right
        if isinstance(op, ast.In):
            return bool(left in right)
        if isinstance(op, ast.NotIn):
            return bool(left not in right)
    except TypeError as exc:
        raise CalculatorError(str(exc)) from None
    raise CalculatorError(f"unsupported comparison: {type(op).__name__}")


def _clean_float(x: float) -> float | str:
    if math.isnan(x):
        return "nan"
    if math.isinf(x):
        return "inf" if x > 0 else "-inf"
    if x == 0.0:
        return 0.0
    if abs(x) < 1e12:
        return float(f"{x:.12g}")
    return float(f"{x:.15g}")


def _normalize_value(value: Any, *, depth: int = 0, seen: set[int] | None = None) -> Any:
    if depth > MAX_NORMALIZE_DEPTH:
        raise CalculatorError("result nesting depth exceeds limit")
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        if value.bit_length() > MAX_ARITH_INT_BITS:
            raise CalculatorError("integer in result exceeds bit-length limit")
        return value
    if isinstance(value, float):
        return _clean_float(value)
    if isinstance(value, Fraction):
        if value.numerator.bit_length() > MAX_ARITH_INT_BITS or value.denominator.bit_length() > MAX_ARITH_INT_BITS:
            raise CalculatorError("Fraction in result exceeds bit-length limit")
        try:
            return str(value)
        except ValueError as exc:
            raise CalculatorError(str(exc)) from None
    if isinstance(value, Decimal):
        if value.is_finite() and abs(value.adjusted()) > 3600:
            raise CalculatorError("Decimal in result exceeds exponent limit")
        try:
            return str(value)
        except ValueError as exc:
            raise CalculatorError(str(exc)) from None
    if isinstance(value, range):
        if len(value) <= 200:
            return list(value)
        return f"range({value.start}, {value.stop}, {value.step})"

    obj_id = id(value)
    active = set() if seen is None else seen
    if isinstance(value, (list, tuple)):
        if obj_id in active:
            raise CalculatorError("cyclic reference in result")
        active.add(obj_id)
        try:
            return [_normalize_value(item, depth=depth + 1, seen=active) for item in value]
        finally:
            active.discard(obj_id)
    if isinstance(value, set):
        items = [_normalize_value(item, depth=depth + 1, seen=active) for item in value]
        try:
            items.sort()
        except TypeError:
            pass
        return items
    if isinstance(value, dict):
        if obj_id in active:
            raise CalculatorError("cyclic reference in result")
        active.add(obj_id)
        try:
            out: dict[str, Any] = {}
            for k, v in value.items():
                key_str = k if isinstance(k, str) else str(k)
                out[key_str] = _normalize_value(v, depth=depth + 1, seen=active)
            return out
        finally:
            active.discard(obj_id)
    if isinstance(value, (type({}.keys()), type({}.values()), type({}.items()))):
        return [_normalize_value(item, depth=depth + 1, seen=active) for item in value]
    if isinstance(value, _UserFunction):
        return f"<function {value.name}>"
    if isinstance(value, _SafeNamespace):
        return f"<module {value._label}>"
    if isinstance(value, random.Random):
        return "<rng>"
    if isinstance(value, Iterator):
        return "<generator>"
    return f"<{type(value).__name__}>"


def _estimate_json_chars(value: Any, limit: int) -> int:
    """Fast exact-enough JSON serialized size estimator that short-circuits above `limit`."""
    if value is None:
        return 4
    if isinstance(value, bool):
        return 4 if value else 5
    if isinstance(value, int):
        return len(str(value))
    if isinstance(value, float):
        return len(repr(value))
    if isinstance(value, str):
        return len(value) + 2
    if isinstance(value, list):
        total = 2
        for idx, item in enumerate(value):
            if idx:
                total += 2
            total += _estimate_json_chars(item, limit - total)
            if total > limit:
                return total
        return total
    if isinstance(value, dict):
        total = 2
        for idx, (k, v) in enumerate(value.items()):
            if idx:
                total += 2
            total += len(k) + 4
            if total > limit:
                return total
            total += _estimate_json_chars(v, limit - total)
            if total > limit:
                return total
        return total
    return len(str(value)) + 2


def _extract_compact_bindings(bindings: dict[str, Any], max_chars: int) -> dict[str, Any] | None:
    compact: dict[str, Any] = {}
    used_chars = 2
    for name, raw_val in bindings.items():
        if len(compact) >= _COMPACT_BINDING_MAX_ITEMS:
            break
        if name.startswith("_"):
            continue
        if isinstance(raw_val, (_UserFunction, _SafeNamespace, random.Random, Iterator)) or callable(raw_val):
            continue
        if isinstance(raw_val, (list, tuple, set, dict)) and len(raw_val) > _COMPACT_BINDING_MAX_ITEMS:
            continue
        if isinstance(raw_val, str) and len(raw_val) > 200:
            continue
        try:
            norm = _normalize_value(raw_val)
        except CalculatorError:
            continue
        entry_chars = len(name) + 6 + _estimate_json_chars(norm, _COMPACT_BINDING_MAX_CHARS + 1)
        if entry_chars > _COMPACT_BINDING_MAX_CHARS:
            continue
        if used_chars + entry_chars > max_chars:
            break
        compact[name] = norm
        used_chars += entry_chars
    return compact if compact else None


class _Evaluator:
    def __init__(self, *, max_ops: int, deadline: float, stdout_limit: int) -> None:
        self.max_ops = max_ops
        self.deadline = deadline
        self.stdout_limit = stdout_limit
        self.ops = 0
        self.recursion_depth = 0
        self._stdout_chunks: list[str] = []
        self._stdout_len = 0
        self._stdout_truncated = False
        self._root_scope = self._build_root_scope()

    def tick(self, cost: int = 1) -> None:
        self.ops += cost
        if self.ops > self.max_ops:
            raise CalculatorError(f"operation budget exceeded ({self.max_ops} ops)")
        if (self.ops & (_DEADLINE_CHECK_STRIDE - 1)) == 0 and time.monotonic() > self.deadline:
            raise CalculatorError("calculation timed out")

    def get_stdout(self) -> str:
        text = "".join(self._stdout_chunks)
        if self._stdout_truncated:
            suffix = "... [truncated]"
            if len(text) + len(suffix) > self.stdout_limit:
                keep = max(0, self.stdout_limit - len(suffix))
                text = text[:keep] + suffix
            else:
                text = text + suffix
        return text[: self.stdout_limit]

    def _safe_print(self, *args: Any, **kwargs: Any) -> None:
        sep = kwargs.pop("sep", " ")
        end = kwargs.pop("end", "\n")
        if kwargs:
            raise CalculatorError(f"unsupported print keyword(s): {', '.join(sorted(kwargs))}")
        if not isinstance(sep, str) or not isinstance(end, str):
            raise CalculatorError("print sep and end must be strings")
        parts: list[str] = []
        for a in args:
            s = str(a)
            if len(s) > MAX_STR_LEN:
                raise CalculatorError("printed value exceeds string length limit")
            parts.append(s)
        line = sep.join(parts) + end
        if self._stdout_truncated:
            return
        remaining = self.stdout_limit - self._stdout_len
        if len(line) <= remaining:
            self._stdout_chunks.append(line)
            self._stdout_len += len(line)
        else:
            if remaining > 0:
                self._stdout_chunks.append(line[:remaining])
                self._stdout_len += remaining
            self._stdout_truncated = True

    def _iter_bounded(self, iterable: Any) -> Iterator[Any]:
        try:
            it = iter(iterable)
        except TypeError as exc:
            raise CalculatorError(str(exc)) from None
        count = 0
        for item in it:
            self.tick()
            count += 1
            if count > MAX_COLLECTION_SIZE:
                raise CalculatorError(f"iteration exceeds MAX_COLLECTION_SIZE ({MAX_COLLECTION_SIZE})")
            yield item

    def _safe_range(self, *args: Any) -> range:
        if not 1 <= len(args) <= 3:
            raise CalculatorError("range expects 1 to 3 integer arguments")
        int_args = [_as_int(a, "range argument") for a in args]
        try:
            r = range(*int_args)
        except ValueError as exc:
            raise CalculatorError(str(exc)) from None
        if len(r) > MAX_COLLECTION_SIZE:
            raise CalculatorError(f"range length ({len(r)}) exceeds MAX_COLLECTION_SIZE ({MAX_COLLECTION_SIZE})")
        return r

    def _safe_pow(self, *args: Any) -> Any:
        if len(args) == 2:
            return _bounded_pow(args[0], args[1])
        if len(args) == 3:
            base = _as_int(args[0], "pow base")
            exp = _as_int(args[1], "pow exponent")
            mod = _as_int(args[2], "pow modulus")
            if base.bit_length() > MAX_INT_BITS or exp.bit_length() > MAX_INT_BITS or mod.bit_length() > MAX_INT_BITS:
                raise CalculatorError(f"modular pow arguments exceed MAX_INT_BITS ({MAX_INT_BITS})")
            try:
                return pow(base, exp, mod)
            except ValueError as exc:
                raise CalculatorError(str(exc)) from None
        raise CalculatorError("pow expects 2 or 3 arguments")

    def _safe_int(self, *args: Any) -> int:
        if len(args) == 0:
            return 0
        if len(args) == 1:
            x = args[0]
            if isinstance(x, str) and len(x) > 1000:
                raise CalculatorError("int() string too long")
            if isinstance(x, Decimal):
                if not x.is_finite():
                    raise CalculatorError("cannot convert non-finite Decimal to int")
                adj = x.adjusted()
                if adj < 0:
                    return 0
                if adj > 3600:
                    raise CalculatorError("Decimal integer exceeds limit")
            elif isinstance(x, Fraction):
                if x.numerator.bit_length() > MAX_ARITH_INT_BITS or x.denominator.bit_length() > MAX_ARITH_INT_BITS:
                    raise CalculatorError("Fraction integer exceeds bit-length limit")
            try:
                return _check_int_result(int(x))
            except (ValueError, TypeError, OverflowError) as exc:
                raise CalculatorError(str(exc)) from None
        if len(args) == 2:
            s, base = args
            if not isinstance(s, str) or len(s) > 1000:
                raise CalculatorError("int(str, base) expects a short string")
            bi = _as_int(base, "base")
            try:
                return _check_int_result(int(s, bi))
            except ValueError as exc:
                raise CalculatorError(str(exc)) from None
        raise CalculatorError("int expects at most 2 arguments")

    def _safe_str(self, *args: Any) -> str:
        if len(args) == 0:
            return ""
        if len(args) == 1:
            x = args[0]
            if isinstance(x, Fraction):
                if x.numerator.bit_length() > MAX_ARITH_INT_BITS or x.denominator.bit_length() > MAX_ARITH_INT_BITS:
                    raise CalculatorError("Fraction exceeds bit-length limit")
            try:
                s = str(x)
            except ValueError as exc:
                raise CalculatorError(str(exc)) from None
            if len(s) > MAX_STR_LEN:
                raise CalculatorError("str() result exceeds length limit")
            return s
        raise CalculatorError("str expects at most 1 argument")

    def _safe_fraction(self, *args: Any) -> Fraction:
        if len(args) > 2:
            raise CalculatorError("Fraction expects at most 2 arguments")
        for a in args:
            if isinstance(a, str):
                if len(a) > 200:
                    raise CalculatorError("Fraction string too long")
                lowered = a.strip().lower()
                if 'e' in lowered:
                    parts = lowered.split('e')
                    if len(parts) == 2:
                        try:
                            exp_val = int(parts[1].strip())
                        except ValueError:
                            exp_val = None
                        if exp_val is not None and abs(exp_val) > 3600:
                            raise CalculatorError("Fraction exponent exceeds limit")
            if isinstance(a, int) and not isinstance(a, bool) and a.bit_length() > MAX_ARITH_INT_BITS:
                raise CalculatorError("Fraction integer exceeds bit-length limit")
            if isinstance(a, Decimal):
                if not a.is_finite():
                    raise CalculatorError("cannot convert non-finite Decimal to Fraction")
                if abs(a.adjusted()) > 3600:
                    raise CalculatorError("Decimal exponent exceeds Fraction limit")
            elif isinstance(a, Fraction):
                if a.numerator.bit_length() > MAX_ARITH_INT_BITS or a.denominator.bit_length() > MAX_ARITH_INT_BITS:
                    raise CalculatorError("Fraction exceeds bit-length limit")
        try:
            frac = Fraction(*args)
        except (ValueError, ZeroDivisionError, TypeError) as exc:
            raise CalculatorError(str(exc)) from None
        if frac.numerator.bit_length() > MAX_ARITH_INT_BITS or frac.denominator.bit_length() > MAX_ARITH_INT_BITS:
            raise CalculatorError("Fraction result exceeds bit-length limit")
        return frac

    def _safe_decimal(self, *args: Any) -> Decimal:
        if len(args) > 1:
            raise CalculatorError("Decimal expects at most 1 argument")
        if args and isinstance(args[0], str) and len(args[0]) > 200:
            raise CalculatorError("Decimal string too long")
        try:
            return Decimal(*args)
        except (DecimalException, ValueError, TypeError) as exc:
            raise CalculatorError(str(exc)) from None

    def _safe_factorial(self, n: Any) -> int:
        ni = _as_int(n, "factorial argument")
        if ni < 0 or ni > MAX_FACTORIAL_N:
            raise CalculatorError(f"factorial argument must be in [0, {MAX_FACTORIAL_N}]")
        return math.factorial(ni)

    def _safe_comb(self, n: Any, k: Any) -> int:
        ni = _as_int(n, "comb n")
        ki = _as_int(k, "comb k")
        if ni < 0 or ki < 0 or ni > MAX_COMB_N:
            raise CalculatorError(f"comb requires 0 <= n <= {MAX_COMB_N} and k >= 0")
        return _check_int_result(math.comb(ni, ki))

    def _safe_perm(self, n: Any, k: Any = None) -> int:
        ni = _as_int(n, "perm n")
        if ni < 0 or ni > MAX_PERM_N:
            raise CalculatorError(f"perm requires 0 <= n <= {MAX_PERM_N}")
        if k is None:
            return _check_int_result(math.perm(ni))
        ki = _as_int(k, "perm k")
        if ki < 0:
            raise CalculatorError("perm requires k >= 0")
        return _check_int_result(math.perm(ni, ki))

    def _safe_gcd(self, *args: Any) -> int:
        ints = [_as_int(a, "gcd argument") for a in args]
        return math.gcd(*ints)

    def _safe_lcm(self, *args: Any) -> int:
        ints = [_as_int(a, "lcm argument") for a in args]
        acc = 1
        for x in ints:
            acc = math.lcm(acc, x)
            _check_int_result(acc)
        return acc

    def _safe_list(self, *args: Any) -> list[Any]:
        if not args:
            return []
        if len(args) > 1:
            raise CalculatorError("list expects at most 1 argument")
        return list(self._iter_bounded(args[0]))

    def _safe_tuple(self, *args: Any) -> tuple[Any, ...]:
        if not args:
            return ()
        if len(args) > 1:
            raise CalculatorError("tuple expects at most 1 argument")
        return tuple(self._iter_bounded(args[0]))

    def _safe_set(self, *args: Any) -> set[Any]:
        if not args:
            return set()
        if len(args) > 1:
            raise CalculatorError("set expects at most 1 argument")
        return set(self._iter_bounded(args[0]))

    def _safe_dict(self, *args: Any, **kwargs: Any) -> dict[Any, Any]:
        if len(args) > 1:
            raise CalculatorError("dict expects at most 1 positional argument")
        out: dict[Any, Any] = {}
        if args:
            src = args[0]
            if isinstance(src, dict):
                if len(src) > MAX_COLLECTION_SIZE:
                    raise CalculatorError("dict exceeds MAX_COLLECTION_SIZE")
                out.update(src)
            else:
                for pair in self._iter_bounded(src):
                    if not isinstance(pair, (tuple, list)) or len(pair) != 2:
                        raise CalculatorError("dict() iterable elements must be length-2 pairs")
                    if len(out) >= MAX_COLLECTION_SIZE:
                        raise CalculatorError("dict exceeds MAX_COLLECTION_SIZE")
                    out[pair[0]] = pair[1]
        if kwargs:
            if len(out) + len(kwargs) > MAX_COLLECTION_SIZE:
                raise CalculatorError("dict exceeds MAX_COLLECTION_SIZE")
            out.update(kwargs)
        return out

    def _safe_sum(self, iterable: Any, start: Any = 0) -> Any:
        if isinstance(start, str):
            raise CalculatorError("sum() cannot concatenate strings; use ''.join()")
        total = start
        for item in self._iter_bounded(iterable):
            total = _bounded_add(total, item)
        return total

    def _wrap_key(self, key_fn: Any) -> Callable[[Any], Any] | None:
        if key_fn is None:
            return None
        return lambda x: self._call_callable(key_fn, (x,), {})

    def _safe_sorted(self, iterable: Any, *, key: Any = None, reverse: bool = False) -> list[Any]:
        items = list(self._iter_bounded(iterable))
        try:
            return sorted(items, key=self._wrap_key(key), reverse=bool(reverse))
        except TypeError as exc:
            raise CalculatorError(str(exc)) from None

    def _safe_min_max(self, is_max: bool, *args: Any, **kwargs: Any) -> Any:
        key_fn = kwargs.pop("key", None)
        has_default = "default" in kwargs
        default_val = kwargs.pop("default", None)
        if kwargs:
            raise CalculatorError(f"unexpected keyword argument(s): {', '.join(sorted(kwargs))}")
        if not args:
            raise CalculatorError(f"{'max' if is_max else 'min'} expected at least 1 argument")
        if len(args) == 1:
            items = list(self._iter_bounded(args[0]))
            if not items:
                if has_default:
                    return default_val
                raise CalculatorError(f"{'max' if is_max else 'min'} iterable is empty")
        else:
            if has_default:
                raise CalculatorError("default cannot be used with multiple positional arguments")
            items = list(args)
        wrapped_key = self._wrap_key(key_fn)
        try:
            if is_max:
                return max(items, key=wrapped_key) if wrapped_key else max(items)
            return min(items, key=wrapped_key) if wrapped_key else min(items)
        except TypeError as exc:
            raise CalculatorError(str(exc)) from None

    def _safe_any(self, iterable: Any) -> bool:
        for item in self._iter_bounded(iterable):
            if item:
                return True
        return False

    def _safe_all(self, iterable: Any) -> bool:
        for item in self._iter_bounded(iterable):
            if not item:
                return False
        return True

    def _safe_rng(self, seed: Any = 42) -> random.Random:
        if seed is not None and not isinstance(seed, (int, float, str)):
            raise CalculatorError("rng seed must be int, float, str, or None")
        return random.Random(seed)

    def _safe_simulate_gacha(self, config: Any) -> dict[str, Any]:
        if time.monotonic() > self.deadline:
            raise CalculatorError("calculation timed out")
        res = simulate_gacha(config, _deadline=self.deadline)
        self.tick(max(1, int(res["trials"]) // 100))
        return res

    def _bounded_stats_input(self, xs: Any, name: str) -> Iterable[Any]:
        if isinstance(xs, (str, bytes, dict)):
            raise CalculatorError(f"{name} expects a sequence or iterable of numbers")
        return self._iter_bounded(xs)

    def _safe_mean(self, xs: Any) -> float:
        return mean(self._bounded_stats_input(xs, "mean"))

    def _safe_median(self, xs: Any) -> float:
        return median(self._bounded_stats_input(xs, "median"))

    def _safe_stdev(self, xs: Any) -> float:
        return stdev(self._bounded_stats_input(xs, "stdev"))

    def _safe_quantile(self, xs: Any, q: Any) -> float:
        return quantile(self._bounded_stats_input(xs, "quantile"), q)

    def _safe_quantiles(self, xs: Any, qs: Any) -> list[float]:
        return quantiles(self._bounded_stats_input(xs, "quantiles"), self._bounded_stats_input(qs, "qs"))

    def _safe_discrete_convolve(self, dist_a: Any, dist_b: Any) -> dict[int, float]:
        if time.monotonic() > self.deadline:
            raise CalculatorError("calculation timed out")
        res = discrete_convolve(dist_a, dist_b)
        self.tick(max(1, len(res) // 10))
        return res

    def _safe_math_call(self, fn: Callable[..., Any]) -> Callable[..., Any]:
        def _wrapped(*args: Any, **kwargs: Any) -> Any:
            try:
                return fn(*args, **kwargs)
            except (ValueError, OverflowError, TypeError, ZeroDivisionError) as exc:
                raise CalculatorError(str(exc)) from None
        return _wrapped

    def _build_root_scope(self) -> _Scope:
        math_members: dict[str, Any] = {
            "ceil": self._safe_math_call(math.ceil),
            "floor": self._safe_math_call(math.floor),
            "trunc": self._safe_math_call(math.trunc),
            "sqrt": self._safe_math_call(math.sqrt),
            "exp": self._safe_math_call(math.exp),
            "log": self._safe_math_call(math.log),
            "log2": self._safe_math_call(math.log2),
            "log10": self._safe_math_call(math.log10),
            "comb": self._safe_comb,
            "perm": self._safe_perm,
            "factorial": self._safe_factorial,
            "gcd": self._safe_gcd,
            "lcm": self._safe_lcm,
            "isfinite": self._safe_math_call(math.isfinite),
            "isclose": self._safe_math_call(math.isclose),
            "pi": math.pi,
            "e": math.e,
            "inf": math.inf,
        }
        scope = _Scope(parent=None)
        scope.bindings.update(math_members)
        scope.bindings.update(
            {
                "math": _SafeNamespace("math", math_members),
                # Builtins
                "abs": self._safe_math_call(abs),
                "all": self._safe_all,
                "any": self._safe_any,
                "bool": bool,
                "dict": self._safe_dict,
                "divmod": self._safe_math_call(divmod),
                "enumerate": enumerate,
                "float": self._safe_math_call(float),
                "int": self._safe_int,
                "len": self._safe_math_call(len),
                "list": self._safe_list,
                "max": lambda *a, **kw: self._safe_min_max(True, *a, **kw),
                "min": lambda *a, **kw: self._safe_min_max(False, *a, **kw),
                "pow": self._safe_pow,
                "print": self._safe_print,
                "range": self._safe_range,
                "reversed": self._safe_math_call(reversed),
                "round": self._safe_math_call(round),
                "set": self._safe_set,
                "sorted": self._safe_sorted,
                "str": self._safe_str,
                "sum": self._safe_sum,
                "tuple": self._safe_tuple,
                "zip": zip,
                "Fraction": self._safe_fraction,
                "Decimal": self._safe_decimal,
                # Stats & probability helpers
                "mean": self._safe_mean,
                "median": self._safe_median,
                "stdev": self._safe_stdev,
                "quantile": self._safe_quantile,
                "quantiles": self._safe_quantiles,
                "binom_pmf": binom_pmf,
                "binom_cdf": binom_cdf,
                "at_least_one": at_least_one,
                "discrete_convolve": self._safe_discrete_convolve,
                "rng": self._safe_rng,
                "simulate_gacha": self._safe_simulate_gacha,
            }
        )
        return scope

    # Explicit safe attribute/method dispatch without getattr().
    def _resolve_attribute(self, obj: Any, attr: str) -> Any:
        if attr.startswith("_"):
            raise CalculatorError(f"disallowed attribute access: '.{attr}'")
        obj_type = type(obj)

        if obj_type is _SafeNamespace:
            return obj.lookup(attr)

        if obj_type is Fraction:
            if attr == "numerator":
                return obj.numerator
            if attr == "denominator":
                return obj.denominator
            raise CalculatorError(f"disallowed Fraction attribute: '.{attr}'")

        if obj_type is list:
            return self._bind_list_method(obj, attr)
        if obj_type is dict:
            return self._bind_dict_method(obj, attr)
        if obj_type is set:
            return self._bind_set_method(obj, attr)
        if obj_type is str:
            return self._bind_str_method(obj, attr)
        if obj_type is random.Random:
            return self._bind_random_method(obj, attr)

        raise CalculatorError(f"attribute access '.{attr}' not allowed on type '{obj_type.__name__}'")

    def _bind_list_method(self, obj: list[Any], attr: str) -> Callable[..., Any]:
        if attr == "append":
            def _append(val: Any) -> None:
                if len(obj) >= MAX_COLLECTION_SIZE:
                    raise CalculatorError(f"list exceeds MAX_COLLECTION_SIZE ({MAX_COLLECTION_SIZE})")
                obj.append(val)
            return _append
        if attr == "extend":
            def _extend(iterable: Any) -> None:
                extra = list(self._iter_bounded(iterable))
                if len(obj) + len(extra) > MAX_COLLECTION_SIZE:
                    raise CalculatorError(f"list exceeds MAX_COLLECTION_SIZE ({MAX_COLLECTION_SIZE})")
                obj.extend(extra)
            return _extend
        if attr == "pop":
            return self._safe_math_call(obj.pop)
        if attr == "sort":
            def _sort(*, key: Any = None, reverse: bool = False) -> None:
                try:
                    obj.sort(key=self._wrap_key(key), reverse=bool(reverse))
                except TypeError as exc:
                    raise CalculatorError(str(exc)) from None
            return _sort
        if attr == "reverse":
            return obj.reverse
        if attr == "copy":
            return obj.copy
        if attr == "count":
            return obj.count
        if attr == "index":
            return self._safe_math_call(obj.index)
        raise CalculatorError(f"disallowed list method: '.{attr}'")

    def _bind_dict_method(self, obj: dict[Any, Any], attr: str) -> Callable[..., Any]:
        if attr == "get":
            return obj.get
        if attr == "keys":
            return obj.keys
        if attr == "values":
            return obj.values
        if attr == "items":
            return obj.items
        if attr == "pop":
            return self._safe_math_call(obj.pop)
        if attr == "copy":
            return obj.copy
        if attr == "setdefault":
            def _setdefault(key: Any, default: Any = None) -> Any:
                if key not in obj and len(obj) >= MAX_COLLECTION_SIZE:
                    raise CalculatorError(f"dict exceeds MAX_COLLECTION_SIZE ({MAX_COLLECTION_SIZE})")
                return obj.setdefault(key, default)
            return _setdefault
        if attr == "update":
            def _update(*args: Any, **kwargs: Any) -> None:
                addition = self._safe_dict(*args, **kwargs)
                if len(obj) + len(addition) > MAX_COLLECTION_SIZE:
                    # Only fail if union genuinely exceeds limit.
                    if len(set(obj.keys()) | set(addition.keys())) > MAX_COLLECTION_SIZE:
                        raise CalculatorError(f"dict exceeds MAX_COLLECTION_SIZE ({MAX_COLLECTION_SIZE})")
                obj.update(addition)
            return _update
        raise CalculatorError(f"disallowed dict method: '.{attr}'")

    def _bind_set_method(self, obj: set[Any], attr: str) -> Callable[..., Any]:
        if attr == "add":
            def _add(val: Any) -> None:
                if val not in obj and len(obj) >= MAX_COLLECTION_SIZE:
                    raise CalculatorError(f"set exceeds MAX_COLLECTION_SIZE ({MAX_COLLECTION_SIZE})")
                try:
                    obj.add(val)
                except TypeError as exc:
                    raise CalculatorError(str(exc)) from None
            return _add
        if attr == "update":
            def _update(*iterables: Any) -> None:
                for it in iterables:
                    for item in self._iter_bounded(it):
                        if item not in obj and len(obj) >= MAX_COLLECTION_SIZE:
                            raise CalculatorError(f"set exceeds MAX_COLLECTION_SIZE ({MAX_COLLECTION_SIZE})")
                        obj.add(item)
            return _update
        if attr == "discard":
            return obj.discard
        if attr == "remove":
            return self._safe_math_call(obj.remove)
        if attr == "union":
            def _union(*iterables: Any) -> set[Any]:
                out = set(obj)
                for it in iterables:
                    for item in self._iter_bounded(it):
                        if item not in out and len(out) >= MAX_COLLECTION_SIZE:
                            raise CalculatorError(f"set exceeds MAX_COLLECTION_SIZE ({MAX_COLLECTION_SIZE})")
                        out.add(item)
                return out
            return _union
        if attr == "intersection":
            def _intersection(*iterables: Any) -> set[Any]:
                out = set(obj)
                for it in iterables:
                    out.intersection_update(self._iter_bounded(it))
                return out
            return _intersection
        if attr == "difference":
            def _difference(*iterables: Any) -> set[Any]:
                out = set(obj)
                for it in iterables:
                    out.difference_update(self._iter_bounded(it))
                return out
            return _difference
        if attr == "copy":
            return obj.copy
        raise CalculatorError(f"disallowed set method: '.{attr}'")

    def _bind_str_method(self, obj: str, attr: str) -> Callable[..., Any]:
        if attr == "strip":
            return self._safe_math_call(obj.strip)
        if attr == "lower":
            return obj.lower
        if attr == "upper":
            return obj.upper
        if attr == "startswith":
            return self._safe_math_call(obj.startswith)
        if attr == "endswith":
            return self._safe_math_call(obj.endswith)
        if attr == "split":
            def _split(sep: Any = None, maxsplit: int = -1) -> list[str]:
                try:
                    parts = obj.split(sep, maxsplit)
                except (TypeError, ValueError) as exc:
                    raise CalculatorError(str(exc)) from None
                if len(parts) > MAX_COLLECTION_SIZE:
                    raise CalculatorError(f"split result exceeds MAX_COLLECTION_SIZE ({MAX_COLLECTION_SIZE})")
                return parts
            return _split
        if attr == "join":
            def _join(iterable: Any) -> str:
                parts: list[str] = []
                total_len = 0
                sep_len = len(obj)
                for item in self._iter_bounded(iterable):
                    if not isinstance(item, str):
                        raise CalculatorError("str.join expects string elements")
                    total_len += len(item) + (sep_len if parts else 0)
                    if total_len > MAX_STR_LEN:
                        raise CalculatorError(f"str.join result exceeds MAX_STR_LEN ({MAX_STR_LEN})")
                    parts.append(item)
                return obj.join(parts)
            return _join
        if attr == "replace":
            def _replace(old: Any, new: Any, count: int = -1) -> str:
                if not isinstance(old, str) or not isinstance(new, str):
                    raise CalculatorError("str.replace expects string arguments")
                ci = _as_int(count, "replace count")
                if len(new) > len(old):
                    occurrences = obj.count(old) if old else len(obj) + 1
                    if ci >= 0:
                        occurrences = min(occurrences, ci)
                    projected = len(obj) + occurrences * (len(new) - len(old))
                    if projected > MAX_STR_LEN:
                        raise CalculatorError(f"str.replace result exceeds MAX_STR_LEN ({MAX_STR_LEN})")
                return obj.replace(old, new, ci)
            return _replace
        raise CalculatorError(f"disallowed str method: '.{attr}'")

    def _bind_random_method(self, obj: random.Random, attr: str) -> Callable[..., Any]:
        if attr == "random":
            return obj.random
        if attr == "uniform":
            return self._safe_math_call(obj.uniform)
        if attr == "randint":
            return self._safe_math_call(obj.randint)
        if attr == "randrange":
            return self._safe_math_call(obj.randrange)
        if attr == "choice":
            return self._safe_math_call(obj.choice)
        if attr == "gauss":
            return self._safe_math_call(obj.gauss)
        if attr == "choices":
            def _choices(population: Any, weights: Any = None, *, cum_weights: Any = None, k: int = 1) -> list[Any]:
                ki = _as_int(k, "choices k")
                if ki < 0 or ki > MAX_COLLECTION_SIZE:
                    raise CalculatorError(f"choices k must be in [0, {MAX_COLLECTION_SIZE}]")
                self.tick(max(1, ki // 16))
                try:
                    return obj.choices(population, weights=weights, cum_weights=cum_weights, k=ki)
                except (ValueError, TypeError, IndexError) as exc:
                    raise CalculatorError(str(exc)) from None
            return _choices
        if attr == "shuffle":
            def _shuffle(xs: Any) -> None:
                if type(xs) is not list:
                    raise CalculatorError("shuffle expects a list")
                if len(xs) > MAX_COLLECTION_SIZE:
                    raise CalculatorError("shuffle list exceeds MAX_COLLECTION_SIZE")
                self.tick(max(1, len(xs) // 16))
                obj.shuffle(xs)
            return _shuffle
        raise CalculatorError(f"disallowed random.Random method: '.{attr}'")

    # Statement execution
    def exec_block(self, stmts: Sequence[ast.stmt], scope: _Scope) -> None:
        for stmt in stmts:
            self.exec_stmt(stmt, scope)

    def exec_stmt(self, stmt: ast.stmt, scope: _Scope) -> Any:
        self.tick()
        if isinstance(stmt, ast.Expr):
            return self.eval_expr(stmt.value, scope)
        if isinstance(stmt, ast.Assign):
            val = self.eval_expr(stmt.value, scope)
            for target in stmt.targets:
                self._assign(target, val, scope)
            return None
        if isinstance(stmt, ast.AnnAssign):
            if stmt.value is not None:
                val = self.eval_expr(stmt.value, scope)
                self._assign(stmt.target, val, scope)
            return None
        if isinstance(stmt, ast.AugAssign):
            rhs = self.eval_expr(stmt.value, scope)
            if isinstance(stmt.target, ast.Name):
                cur = scope.get(stmt.target.id)
                new_val = self._apply_augop(stmt.op, cur, rhs)
                scope.set(stmt.target.id, new_val)
            elif isinstance(stmt.target, ast.Subscript):
                container = self.eval_expr(stmt.target.value, scope)
                key = self._eval_slice_or_expr(stmt.target.slice, scope)
                cur = self._get_subscript(container, key)
                new_val = self._apply_augop(stmt.op, cur, rhs)
                self._set_subscript(container, key, new_val)
            else:
                raise CalculatorError("disallowed augmented assignment target")
            return None
        if isinstance(stmt, ast.Delete):
            for target in stmt.targets:
                if isinstance(target, ast.Name):
                    scope.delete(target.id)
                elif isinstance(target, ast.Subscript):
                    container = self.eval_expr(target.value, scope)
                    key = self._eval_slice_or_expr(target.slice, scope)
                    if type(container) not in (list, dict):
                        raise CalculatorError("del subscript only allowed on list or dict")
                    try:
                        del container[key]
                    except (KeyError, IndexError, TypeError) as exc:
                        raise CalculatorError(str(exc)) from None
            return None
        if isinstance(stmt, ast.If):
            if self.eval_expr(stmt.test, scope):
                self.exec_block(stmt.body, scope)
            elif stmt.orelse:
                self.exec_block(stmt.orelse, scope)
            return None
        if isinstance(stmt, ast.For):
            iterable = self.eval_expr(stmt.iter, scope)
            try:
                it = iter(iterable)
            except TypeError as exc:
                raise CalculatorError(str(exc)) from None
            broke = False
            for item in it:
                self.tick()
                self._assign(stmt.target, item, scope)
                try:
                    self.exec_block(stmt.body, scope)
                except _ContinueSignal:
                    continue
                except _BreakSignal:
                    broke = True
                    break
            if not broke and stmt.orelse:
                self.exec_block(stmt.orelse, scope)
            return None
        if isinstance(stmt, ast.While):
            broke = False
            while True:
                self.tick()
                if not self.eval_expr(stmt.test, scope):
                    break
                try:
                    self.exec_block(stmt.body, scope)
                except _ContinueSignal:
                    continue
                except _BreakSignal:
                    broke = True
                    break
            if not broke and stmt.orelse:
                self.exec_block(stmt.orelse, scope)
            return None
        if isinstance(stmt, ast.Break):
            raise _BreakSignal()
        if isinstance(stmt, ast.Continue):
            raise _ContinueSignal()
        if isinstance(stmt, ast.Pass):
            return None
        if isinstance(stmt, ast.FunctionDef):
            defaults = tuple(self.eval_expr(d, scope) for d in stmt.args.defaults)
            kw_defaults = tuple(
                _UNSET if d is None else self.eval_expr(d, scope) for d in stmt.args.kw_defaults
            )
            local_names = _collect_local_names(stmt.body, stmt.args)
            fn = _UserFunction(
                name=stmt.name,
                args_node=stmt.args,
                body=stmt.body,
                is_expr=False,
                closure=scope,
                defaults=defaults,
                kw_defaults=kw_defaults,
                local_names=local_names,
            )
            scope.set(stmt.name, fn)
            return None
        if isinstance(stmt, ast.Return):
            val = None if stmt.value is None else self.eval_expr(stmt.value, scope)
            raise _ReturnSignal(val)
        raise CalculatorError(f"unsupported statement: {type(stmt).__name__}")

    def _apply_augop(self, op: ast.operator, cur: Any, rhs: Any) -> Any:
        if isinstance(op, ast.Add) and type(cur) is list:
            extra = list(self._iter_bounded(rhs))
            if len(cur) + len(extra) > MAX_COLLECTION_SIZE:
                raise CalculatorError(f"list exceeds MAX_COLLECTION_SIZE ({MAX_COLLECTION_SIZE})")
            cur.extend(extra)
            return cur
        if isinstance(op, ast.Mult) and type(cur) is list and isinstance(rhs, int) and not isinstance(rhs, bool):
            if rhs > 0 and len(cur) * rhs > MAX_COLLECTION_SIZE:
                raise CalculatorError(f"list exceeds MAX_COLLECTION_SIZE ({MAX_COLLECTION_SIZE})")
            cur *= rhs
            return cur
        return _apply_binop(op, cur, rhs)

    def _assign(self, target: ast.AST, value: Any, scope: _Scope) -> None:
        if isinstance(target, ast.Name):
            scope.set(target.id, value)
            return
        if isinstance(target, ast.Subscript):
            container = self.eval_expr(target.value, scope)
            key = self._eval_slice_or_expr(target.slice, scope)
            self._set_subscript(container, key, value)
            return
        if isinstance(target, (ast.Tuple, ast.List)):
            items = list(self._iter_bounded(value))
            elts = target.elts
            star_idx = -1
            for idx, elt in enumerate(elts):
                if isinstance(elt, ast.Starred):
                    star_idx = idx
                    break
            if star_idx < 0:
                if len(items) != len(elts):
                    raise CalculatorError(f"cannot unpack {len(items)} value(s) into {len(elts)} target(s)")
                for elt, item in zip(elts, items):
                    self._assign(elt, item, scope)
            else:
                after = len(elts) - star_idx - 1
                if len(items) < len(elts) - 1:
                    raise CalculatorError("not enough values to unpack")
                for i in range(star_idx):
                    self._assign(elts[i], items[i], scope)
                end = len(items) - after
                star_node = elts[star_idx]
                assert isinstance(star_node, ast.Starred)
                self._assign(star_node.value, items[star_idx:end], scope)
                for j in range(after):
                    self._assign(elts[star_idx + 1 + j], items[end + j], scope)
            return
        raise CalculatorError(f"disallowed assignment target: {type(target).__name__}")

    def _eval_slice_or_expr(self, node: ast.AST, scope: _Scope) -> Any:
        if isinstance(node, ast.Slice):
            lo = None if node.lower is None else self.eval_expr(node.lower, scope)
            hi = None if node.upper is None else self.eval_expr(node.upper, scope)
            step = None if node.step is None else self.eval_expr(node.step, scope)
            return slice(lo, hi, step)
        return self.eval_expr(node, scope)

    def _get_subscript(self, container: Any, key: Any) -> Any:
        if type(container) not in (list, tuple, str, dict, range):
            raise CalculatorError(f"subscripting not allowed on type '{type(container).__name__}'")
        try:
            return container[key]
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise CalculatorError(str(exc)) from None

    def _set_subscript(self, container: Any, key: Any, value: Any) -> None:
        c_type = type(container)
        if c_type is dict:
            if key not in container and len(container) >= MAX_COLLECTION_SIZE:
                raise CalculatorError(f"dict exceeds MAX_COLLECTION_SIZE ({MAX_COLLECTION_SIZE})")
            try:
                container[key] = value
            except TypeError as exc:
                raise CalculatorError(str(exc)) from None
            return
        if c_type is list:
            if isinstance(key, slice):
                extra = list(self._iter_bounded(value))
                if len(container) + len(extra) > MAX_COLLECTION_SIZE:
                    raise CalculatorError(f"list exceeds MAX_COLLECTION_SIZE ({MAX_COLLECTION_SIZE})")
                try:
                    container[key] = extra
                except (TypeError, ValueError) as exc:
                    raise CalculatorError(str(exc)) from None
                return
            try:
                container[key] = value
            except (IndexError, TypeError) as exc:
                raise CalculatorError(str(exc)) from None
            return
        raise CalculatorError(f"item assignment not allowed on type '{c_type.__name__}'")

    # Expression evaluation
    def eval_expr(self, node: ast.AST, scope: _Scope) -> Any:
        self.tick()
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            return scope.get(node.id)
        if isinstance(node, ast.List):
            return self._eval_seq(node.elts, scope)
        if isinstance(node, ast.Tuple):
            return tuple(self._eval_seq(node.elts, scope))
        if isinstance(node, ast.Set):
            items = self._eval_seq(node.elts, scope)
            try:
                return set(items)
            except TypeError as exc:
                raise CalculatorError(str(exc)) from None
        if isinstance(node, ast.Dict):
            out: dict[Any, Any] = {}
            for k_node, v_node in zip(node.keys, node.values):
                if k_node is None:
                    mapping = self.eval_expr(v_node, scope)
                    if type(mapping) is not dict:
                        raise CalculatorError("dict unpacking requires a dict")
                    if len(out) + len(mapping) > MAX_COLLECTION_SIZE:
                        raise CalculatorError(f"dict exceeds MAX_COLLECTION_SIZE ({MAX_COLLECTION_SIZE})")
                    out.update(mapping)
                else:
                    k = self.eval_expr(k_node, scope)
                    v = self.eval_expr(v_node, scope)
                    if k not in out and len(out) >= MAX_COLLECTION_SIZE:
                        raise CalculatorError(f"dict exceeds MAX_COLLECTION_SIZE ({MAX_COLLECTION_SIZE})")
                    try:
                        out[k] = v
                    except TypeError as exc:
                        raise CalculatorError(str(exc)) from None
            return out
        if isinstance(node, ast.JoinedStr):
            parts: list[str] = []
            total_len = 0
            for part in node.values:
                s = self.eval_expr(part, scope)
                if not isinstance(s, str):
                    s = str(s)
                total_len += len(s)
                if total_len > MAX_STR_LEN:
                    raise CalculatorError(f"f-string exceeds MAX_STR_LEN ({MAX_STR_LEN})")
                parts.append(s)
            return "".join(parts)
        if isinstance(node, ast.FormattedValue):
            val = self.eval_expr(node.value, scope)
            if node.conversion == 115:  # !s
                val = str(val)
            elif node.conversion == 114:  # !r
                val = repr(val)
            elif node.conversion == 97:  # !a
                val = ascii(val)
            if node.format_spec is not None:
                spec = self.eval_expr(node.format_spec, scope)
                if not isinstance(spec, str):
                    raise CalculatorError("format specifier must be a string")
                _check_format_spec(spec)
                if not isinstance(val, (type(None), bool, int, float, str, Fraction, Decimal)):
                    raise CalculatorError(f"format spec not allowed on type '{type(val).__name__}'")
                try:
                    formatted = format(val, spec)
                except (ValueError, TypeError) as exc:
                    raise CalculatorError(str(exc)) from None
            else:
                formatted = str(val)
            if len(formatted) > MAX_STR_LEN:
                raise CalculatorError(f"formatted value exceeds MAX_STR_LEN ({MAX_STR_LEN})")
            return formatted
        if isinstance(node, ast.Subscript):
            container = self.eval_expr(node.value, scope)
            key = self._eval_slice_or_expr(node.slice, scope)
            return self._get_subscript(container, key)
        if isinstance(node, ast.BinOp):
            left = self.eval_expr(node.left, scope)
            right = self.eval_expr(node.right, scope)
            return _apply_binop(node.op, left, right)
        if isinstance(node, ast.UnaryOp):
            operand = self.eval_expr(node.operand, scope)
            try:
                if isinstance(node.op, ast.UAdd):
                    return +operand
                if isinstance(node.op, ast.USub):
                    return _check_int_result(-operand)
                if isinstance(node.op, ast.Not):
                    return not operand
                if isinstance(node.op, ast.Invert):
                    return _check_int_result(~operand)
            except TypeError as exc:
                raise CalculatorError(str(exc)) from None
        if isinstance(node, ast.BoolOp):
            if isinstance(node.op, ast.And):
                val: Any = True
                for v_node in node.values:
                    val = self.eval_expr(v_node, scope)
                    if not val:
                        return val
                return val
            val = False
            for v_node in node.values:
                val = self.eval_expr(v_node, scope)
                if val:
                    return val
            return val
        if isinstance(node, ast.Compare):
            left = self.eval_expr(node.left, scope)
            for op, comp in zip(node.ops, node.comparators):
                right = self.eval_expr(comp, scope)
                if not _apply_compare(op, left, right):
                    return False
                left = right
            return True
        if isinstance(node, ast.IfExp):
            if self.eval_expr(node.test, scope):
                return self.eval_expr(node.body, scope)
            return self.eval_expr(node.orelse, scope)
        if isinstance(node, ast.Attribute):
            obj = self.eval_expr(node.value, scope)
            return self._resolve_attribute(obj, node.attr)
        if isinstance(node, ast.Call):
            callee = self.eval_expr(node.func, scope)
            pos_args: list[Any] = []
            for arg in node.args:
                if isinstance(arg, ast.Starred):
                    extra = list(self._iter_bounded(self.eval_expr(arg.value, scope)))
                    if len(pos_args) + len(extra) > MAX_COLLECTION_SIZE:
                        raise CalculatorError("call arguments exceed limit")
                    pos_args.extend(extra)
                else:
                    pos_args.append(self.eval_expr(arg, scope))
            kw_args: dict[str, Any] = {}
            for kw in node.keywords:
                if kw.arg is None:
                    mapping = self.eval_expr(kw.value, scope)
                    if type(mapping) is not dict:
                        raise CalculatorError("keyword unpacking requires a dict")
                    for k, v in mapping.items():
                        if not isinstance(k, str):
                            raise CalculatorError("keyword argument keys must be strings")
                        _check_identifier(k, kind="keyword argument")
                        if k in kw_args:
                            raise CalculatorError(f"duplicate keyword argument '{k}'")
                        kw_args[k] = v
                else:
                    if kw.arg in kw_args:
                        raise CalculatorError(f"duplicate keyword argument '{kw.arg}'")
                    kw_args[kw.arg] = self.eval_expr(kw.value, scope)
            return self._call_callable(callee, tuple(pos_args), kw_args)
        if isinstance(node, ast.ListComp):
            out_list: list[Any] = []
            for val in self._eval_comprehension(node.generators, lambda s: self.eval_expr(node.elt, s), scope):
                if len(out_list) >= MAX_COLLECTION_SIZE:
                    raise CalculatorError(f"list comprehension exceeds MAX_COLLECTION_SIZE ({MAX_COLLECTION_SIZE})")
                out_list.append(val)
            return out_list
        if isinstance(node, ast.SetComp):
            out_set: set[Any] = set()
            for val in self._eval_comprehension(node.generators, lambda s: self.eval_expr(node.elt, s), scope):
                if val not in out_set and len(out_set) >= MAX_COLLECTION_SIZE:
                    raise CalculatorError(f"set comprehension exceeds MAX_COLLECTION_SIZE ({MAX_COLLECTION_SIZE})")
                try:
                    out_set.add(val)
                except TypeError as exc:
                    raise CalculatorError(str(exc)) from None
            return out_set
        if isinstance(node, ast.DictComp):
            out_dict: dict[Any, Any] = {}
            for k, v in self._eval_comprehension(
                node.generators,
                lambda s: (self.eval_expr(node.key, s), self.eval_expr(node.value, s)),
                scope,
            ):
                if k not in out_dict and len(out_dict) >= MAX_COLLECTION_SIZE:
                    raise CalculatorError(f"dict comprehension exceeds MAX_COLLECTION_SIZE ({MAX_COLLECTION_SIZE})")
                try:
                    out_dict[k] = v
                except TypeError as exc:
                    raise CalculatorError(str(exc)) from None
            return out_dict
        if isinstance(node, ast.GeneratorExp):
            # Evaluate outermost iterable eagerly (Python 3 semantics).
            outer_iter = self.eval_expr(node.generators[0].iter, scope)
            return self._eval_comprehension(
                node.generators,
                lambda s: self.eval_expr(node.elt, s),
                scope,
                pre_evaluated_first=outer_iter,
            )
        if isinstance(node, ast.Lambda):
            defaults = tuple(self.eval_expr(d, scope) for d in node.args.defaults)
            kw_defaults = tuple(
                _UNSET if d is None else self.eval_expr(d, scope) for d in node.args.kw_defaults
            )
            return _UserFunction(
                name="<lambda>",
                args_node=node.args,
                body=node.body,
                is_expr=True,
                closure=scope,
                defaults=defaults,
                kw_defaults=kw_defaults,
                local_names=None,
            )
        raise CalculatorError(f"unsupported expression: {type(node).__name__}")

    def _eval_seq(self, elts: Sequence[ast.expr], scope: _Scope) -> list[Any]:
        out: list[Any] = []
        for elt in elts:
            if isinstance(elt, ast.Starred):
                extra = list(self._iter_bounded(self.eval_expr(elt.value, scope)))
                if len(out) + len(extra) > MAX_COLLECTION_SIZE:
                    raise CalculatorError(f"sequence exceeds MAX_COLLECTION_SIZE ({MAX_COLLECTION_SIZE})")
                out.extend(extra)
            else:
                if len(out) >= MAX_COLLECTION_SIZE:
                    raise CalculatorError(f"sequence exceeds MAX_COLLECTION_SIZE ({MAX_COLLECTION_SIZE})")
                out.append(self.eval_expr(elt, scope))
        return out

    def _eval_comprehension(
        self,
        generators: Sequence[ast.comprehension],
        produce: Callable[[_Scope], Any],
        outer_scope: _Scope,
        *,
        pre_evaluated_first: Any = _UNSET,
    ) -> Iterator[Any]:
        first_iter = self.eval_expr(generators[0].iter, outer_scope) if pre_evaluated_first is _UNSET else pre_evaluated_first
        comp_scope = _Scope(parent=outer_scope)

        def _gen(idx: int, cur_iter_obj: Any) -> Iterator[Any]:
            gen = generators[idx]
            try:
                it = iter(cur_iter_obj)
            except TypeError as exc:
                raise CalculatorError(str(exc)) from None
            for item in it:
                self.tick()
                self._assign(gen.target, item, comp_scope)
                matched = True
                for cond in gen.ifs:
                    if not self.eval_expr(cond, comp_scope):
                        matched = False
                        break
                if not matched:
                    continue
                if idx + 1 < len(generators):
                    next_iter = self.eval_expr(generators[idx + 1].iter, comp_scope)
                    yield from _gen(idx + 1, next_iter)
                else:
                    yield produce(comp_scope)

        return _gen(0, first_iter)

    def _call_callable(self, callee: Any, pos_args: tuple[Any, ...], kw_args: dict[str, Any]) -> Any:
        if isinstance(callee, _UserFunction):
            return self._call_user_function(callee, pos_args, kw_args)
        if callable(callee):
            self.tick()
            try:
                return callee(*pos_args, **kw_args)
            except CalculatorError:
                raise
            except (ValueError, TypeError, ZeroDivisionError, OverflowError, KeyError, IndexError, DecimalException) as exc:
                raise CalculatorError(str(exc)) from None
        raise CalculatorError(f"object of type '{type(callee).__name__}' is not callable")

    def _call_user_function(self, fn: _UserFunction, pos_args: tuple[Any, ...], kw_args: dict[str, Any]) -> Any:
        self.tick()
        if self.recursion_depth >= MAX_RECURSION:
            raise CalculatorError(f"maximum recursion depth exceeded ({MAX_RECURSION})")

        args_node = fn.args_node
        frame = _Scope(parent=fn.closure, local_names=fn.local_names)

        posonly = [a.arg for a in args_node.posonlyargs]
        regular = [a.arg for a in args_node.args]
        all_pos = posonly + regular
        kwonly = [a.arg for a in args_node.kwonlyargs]
        n_pos = len(all_pos)
        n_posonly = len(posonly)

        # Bind positional arguments.
        if len(pos_args) > n_pos and args_node.vararg is None:
            raise CalculatorError(f"{fn.name}() takes at most {n_pos} positional argument(s) ({len(pos_args)} given)")
        for idx, val in enumerate(pos_args[:n_pos]):
            frame.set(all_pos[idx], val)
        if args_node.vararg is not None:
            frame.set(args_node.vararg.arg, pos_args[n_pos:])

        # Bind keyword arguments.
        extra_kw: dict[str, Any] = {}
        regular_set = set(regular)
        kwonly_set = set(kwonly)
        posonly_set = set(posonly)
        for k, v in kw_args.items():
            if k in regular_set or k in kwonly_set:
                if k in frame.bindings:
                    raise CalculatorError(f"{fn.name}() got multiple values for argument '{k}'")
                frame.set(k, v)
            elif k in posonly_set and args_node.kwarg is None:
                raise CalculatorError(f"{fn.name}() got positional-only argument '{k}' as keyword")
            elif args_node.kwarg is not None:
                extra_kw[k] = v
            else:
                raise CalculatorError(f"{fn.name}() got unexpected keyword argument '{k}'")
        if args_node.kwarg is not None:
            frame.set(args_node.kwarg.arg, extra_kw)

        # Apply positional defaults (aligned to the right of all_pos).
        default_offset = n_pos - len(fn.defaults)
        for idx, name in enumerate(all_pos):
            if name not in frame.bindings:
                d_idx = idx - default_offset
                if d_idx >= 0:
                    frame.set(name, fn.defaults[d_idx])
                else:
                    raise CalculatorError(f"{fn.name}() missing required argument '{name}'")

        # Apply keyword-only defaults.
        for name, d_val in zip(kwonly, fn.kw_defaults):
            if name not in frame.bindings:
                if d_val is not _UNSET:
                    frame.set(name, d_val)
                else:
                    raise CalculatorError(f"{fn.name}() missing required keyword-only argument '{name}'")

        self.recursion_depth += 1
        try:
            if fn.is_expr:
                return self.eval_expr(fn.body, frame)
            try:
                self.exec_block(fn.body, frame)
            except _ReturnSignal as ret:
                return ret.value
            return None
        finally:
            self.recursion_depth -= 1


def run_calculation(
    code: str,
    *,
    max_ops: int = 250_000,
    timeout_seconds: float = 1.5,
    max_output_chars: int = 4000,
) -> CalculationResult:
    """Validate and execute bounded pure-Python calculation code without eval/exec."""
    started = time.monotonic()

    def _elapsed_ms() -> int:
        return max(0, int((time.monotonic() - started) * 1000))

    if not isinstance(code, str):
        return CalculationResult(status="calculation_error", error="code must be a string", elapsed_ms=_elapsed_ms())
    if len(code) > MAX_CODE_CHARS:
        return CalculationResult(
            status="calculation_error",
            error=f"code length ({len(code)}) exceeds MAX_CODE_CHARS ({MAX_CODE_CHARS})",
            elapsed_ms=_elapsed_ms(),
        )
    if not isinstance(max_ops, int) or isinstance(max_ops, bool) or max_ops < 1:
        return CalculationResult(status="calculation_error", error="max_ops must be a positive integer", elapsed_ms=_elapsed_ms())
    if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)) or timeout_seconds <= 0:
        return CalculationResult(status="calculation_error", error="timeout_seconds must be positive", elapsed_ms=_elapsed_ms())
    if not isinstance(max_output_chars, int) or isinstance(max_output_chars, bool) or max_output_chars < 16:
        return CalculationResult(status="calculation_error", error="max_output_chars must be >= 16", elapsed_ms=_elapsed_ms())

    try:
        tree = ast.parse(code, mode="exec")
    except (SyntaxError, RecursionError, ValueError) as exc:
        return CalculationResult(status="calculation_error", error=f"syntax error: {exc}", elapsed_ms=_elapsed_ms())

    try:
        _validate_node(tree, 0, in_loop=False, in_func=False)
    except CalculatorError as exc:
        return CalculationResult(status="calculation_error", error=str(exc), elapsed_ms=_elapsed_ms())

    stdout_limit = min(MAX_STDOUT_CHARS, max_output_chars)
    evaluator = _Evaluator(
        max_ops=max_ops,
        deadline=started + float(timeout_seconds),
        stdout_limit=stdout_limit,
    )
    user_scope = _Scope(parent=evaluator._root_scope)

    last_expr_value: Any = None
    has_last_expr = False
    try:
        n_stmts = len(tree.body)
        for idx, stmt in enumerate(tree.body):
            val = evaluator.exec_stmt(stmt, user_scope)
            if idx == n_stmts - 1 and isinstance(stmt, ast.Expr):
                has_last_expr = True
                last_expr_value = val
    except CalculatorError as exc:
        return CalculationResult(
            status="calculation_error",
            stdout=evaluator.get_stdout(),
            ops_used=evaluator.ops,
            elapsed_ms=_elapsed_ms(),
            error=str(exc),
        )
    except RecursionError:
        return CalculationResult(
            status="calculation_error",
            stdout=evaluator.get_stdout(),
            ops_used=evaluator.ops,
            elapsed_ms=_elapsed_ms(),
            error="recursion depth exceeded",
        )

    # Extract and normalize result.
    try:
        if "result" in user_scope.bindings:
            normalized = _normalize_value(user_scope.bindings["result"])
        elif has_last_expr:
            normalized = _normalize_value(last_expr_value)
        else:
            normalized = _extract_compact_bindings(user_scope.bindings, max_output_chars)
    except CalculatorError as exc:
        return CalculationResult(
            status="calculation_error",
            stdout=evaluator.get_stdout(),
            ops_used=evaluator.ops,
            elapsed_ms=_elapsed_ms(),
            error=str(exc),
        )

    result_chars = _estimate_json_chars(normalized, max_output_chars + 1)
    if result_chars > max_output_chars:
        return CalculationResult(
            status="calculation_error",
            stdout=evaluator.get_stdout(),
            ops_used=evaluator.ops,
            elapsed_ms=_elapsed_ms(),
            error=f"result size exceeds max_output_chars ({max_output_chars}); return a compact summary instead",
        )

    stdout = evaluator.get_stdout()
    if len(stdout) + result_chars > max_output_chars:
        keep = max(0, max_output_chars - result_chars)
        suffix = "... [truncated]"
        if keep > len(suffix):
            stdout = stdout[: keep - len(suffix)] + suffix
        else:
            stdout = stdout[:keep]

    return CalculationResult(
        status="ok",
        result=normalized,
        stdout=stdout,
        ops_used=evaluator.ops,
        elapsed_ms=_elapsed_ms(),
    )
