"""Design-based totals and ratios on one ordered-by-stratum sample."""

from statistics import NormalDist

import numpy as np

from . import CONFIG


def estimate(
    columns,
    matched,
    groups,
    grouped,
    aggregates,
    design,
    methods,
    rng,
    known_count=False,
    replicates=None,
):
    # Each design entry describes a contiguous slice of the returned rows.
    blocks = []
    start = 0
    for N, n in design:
        blocks.append((slice(start, start + n), N, n))
        start += n
    census = all(N == n for _, N, n in blocks)
    weights = np.concatenate([np.full(n, N / n) for _, N, n in blocks])
    matched = np.asarray(matched, dtype=bool)
    keys = (
        dict.fromkeys(g for g, ok in zip(groups, matched) if ok) if grouped else [None]
    )
    tail = (1 - CONFIG["confidence"]) / 2
    critical = NormalDist().inv_cdf(1 - tail)
    results = {method: [] for method in methods}
    jobs = []
    for key in keys:
        domain = matched & np.array([g == key for g in groups]) if grouped else matched
        for op, col, label in aggregates:
            valid = domain.copy()
            if col is not None:
                valid &= np.fromiter((v is not None for v in columns[col]), bool)
            c = valid.astype(float)
            y = (
                c
                if op == "COUNT"
                else np.array(
                    [float(v) if ok else 0 for v, ok in zip(columns[col], valid)]
                )
            )
            C = np.sum(weights * c)
            point = np.sum(weights * y)
            if op == "AVG" and C:
                point /= C
            if not C and op != "COUNT":
                point = None
            residual = y - point * c if op == "AVG" and C else y
            variance = sum(
                N * N * (1 - n / N) * residual[s].var(ddof=1) / n
                for s, N, n in blocks
                if n < N
            )
            se = np.sqrt(variance) / (C if op == "AVG" and C else 1)
            if not np.isfinite(se) or (point is not None and not np.isfinite(point)):
                raise ValueError("Для оценки нужны конечные числовые значения")
            if known_count and op == "COUNT" and col is None:
                point = sum(N for _, N, _ in blocks)
            exact = census or (known_count and op == "COUNT" and col is None)
            jobs.append((key, label, op, c, y, point, se, exact, int(valid.sum())))
    B = CONFIG["replicates"] if replicates is None else replicates
    draws = [[] for _ in jobs]
    if "bootstrap" in methods:
        for _ in range(B):
            rw = weights.copy()
            for s, N, n in blocks:
                if n < N:
                    counts = np.bincount(rng.integers(n, size=n - 1), minlength=n)
                    rw[s] *= 1 + np.sqrt(1 - n / N) * (n * counts / (n - 1) - 1)
            for values, (_, _, op, c, y, point, *_) in zip(draws, jobs):
                if point is None:
                    continue
                denom = np.sum(rw * c) if op == "AVG" else 1
                if denom:
                    values.append(np.sum(rw * y) / denom)
    for (key, label, op, c, y, point, se, exact, count), values in zip(jobs, draws):
        for method in methods:
            lower = upper = None
            if point is not None and exact:
                lower = upper = point
            elif count and se > 0:
                if method == "clt":
                    lower, upper = point - critical * se, point + critical * se
                elif len(values) >= B * CONFIG["min_valid"]:
                    lower, upper = np.quantile(values, [tail, 1 - tail])
            status = "green"
            if (
                point is None
                or lower is None
                or (not exact and count < CONFIG["red_below"])
            ):
                status = "red"
            elif not exact and (
                count < CONFIG["yellow_below"]
                or not point
                or (upper - lower) / 2 > abs(point) * CONFIG["max_relative_halfwidth"]
            ):
                status = "yellow"
            results[method].append(
                dict(
                    group=key,
                    aggregate=label,
                    estimate=point,
                    ci_lower=lower,
                    ci_upper=upper,
                    matched_n=count,
                    status=status,
                    se=se if point is not None else None,
                    valid_replicates=len(values) if method == "bootstrap" else None,
                )
            )
    return results
