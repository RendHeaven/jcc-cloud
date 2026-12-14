"""金铲铲国服 DataJ 每日阵容排名。需要 Python 3.9+。"""
import argparse
import json
import sys
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

BASE = "https://www.dataj.cc/api/web/"


def fetch(path, **params):
    with urlopen(BASE + path + "?" + urlencode(params), timeout=20) as response:
        data = json.load(response)
    if isinstance(data, dict) and "data" in data:
        return data["data"]
    return data


def rows(data):
    if isinstance(data, dict):
        data = field(data, "list", "records", "items", "comps", "trend")
    if not isinstance(data, list) or not data:
        raise ValueError("列表为空或接口格式不匹配")
    return data


def field(obj, *keys):
    for key in keys:
        if key in obj and obj[key] is not None:
            return obj[key]
    raise ValueError("缺少字段 " + "/".join(keys))


def count(value):
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and value.isdecimal():
        return int(value)
    raise ValueError("需要非负整数次数")


def aggregate(trend, args):
    daily = {}
    for row in rows(trend):
        day = date.fromisoformat(field(row, "date", "statDate", "day"))
        if not args.after < day <= args.through:
            continue
        n = count(field(row, "samples", "totalCount", "gameCount", "count"))
        t = count(field(row, "top4", "top4Count", "topFourCount"))
        w = count(field(row, "wins", "winCount", "firstCount"))
        if day in daily or not n or not w <= t <= n:
            raise ValueError(f"{day} 重复或次数错误")
        daily[day] = dict(samples=n, top4=t, wins=w)
    if len(daily) != (args.through - args.after).days:
        raise ValueError("统计日期不完整")
    daily = {d.isoformat(): daily[d] for d in sorted(daily)}
    rates = [Fraction(r["top4"], r["samples"]) for r in daily.values()]
    if args.rising and any(x >= y for x, y in zip(rates, rates[1:])):
        return None
    totals = {k: sum(r[k] for r in daily.values()) for k in ("samples", "top4", "wins")}
    if totals["samples"] < args.min_samples:
        return None
    for row in [totals, *daily.values()]:
        row["top4Pct"] = round(100 * row["top4"] / row["samples"], 2)
        row["winPct"] = round(100 * row["wins"] / row["samples"], 2)
    return dict(**totals, daily=daily)


def rank(args):
    params = dict(setId=args.set, gameVersion=args.version)
    if args.input:
        data = json.loads(args.input.read_text(encoding="utf-8"))
        if any(data.get(k) != v for k, v in params.items()):
            raise ValueError("输入赛季或版本不符")
    else:
        data = fetch("comp/rank", **params)
    candidates = rows(data)
    if isinstance(data, dict) and "total" in data and count(data["total"]) > len(candidates):
        raise ValueError("阵容列表分页不完整")
    results, errors, seen = [], [], set()
    for comp in candidates:
        cid = count(field(comp, "id", "compId"))
        name = field(comp, "name", "compName")
        if cid in seen:
            raise ValueError(f"重复阵容 {cid}")
        seen.add(cid)
        flag = comp.get("exclusive", comp.get("isExclusive"))
        if cid in args.exclude_id or "专属" in name or flag in (True, "1", "true"):
            continue
        if flag not in (False, "0", "false") and cid not in args.allow_id:
            errors.append(f"{cid} {name} 待核实专属强化要求")
            continue
        try:
            trend = comp["trend"] if args.input else fetch(f"comp/{cid}/trend", **params)
            stats = aggregate(trend, args)
            if stats:
                results.append(dict(id=cid, name=name, **stats))
        except (KeyError, ValueError, OSError, TypeError) as exc:
            errors.append(f"{cid} {name}: {exc}")
    results.sort(key=lambda r: (Fraction(r["top4"], r["samples"]), r["samples"]), reverse=True)
    return dict(**params, after=str(args.after), through=str(args.through),
                fetchedAt=None if args.input else datetime.now(timezone.utc).isoformat(),
                complete=not errors, errors=errors, eligible=len(results), results=results[:args.top])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--set", type=int, required=True)
    p.add_argument("--version")
    p.add_argument("--after", type=date.fromisoformat)
    p.add_argument("--through", type=date.fromisoformat)
    p.add_argument("--min-samples", type=int, default=2000)
    p.add_argument("--top", type=int, default=4)
    p.add_argument("--input", type=Path)
    p.add_argument("--rising", action="store_true")
    p.add_argument("--allow-id", type=int, action="append", default=[])
    p.add_argument("--exclude-id", type=int, action="append", default=[])
    a = p.parse_args()
    if not any((a.version, a.after, a.through, a.input)):
        print(json.dumps(fetch("gamedata/gameVersion", setId=a.set), ensure_ascii=False))
        return 0
    if not (a.version and a.after and a.through and a.after < a.through):
        p.error("排名需 --version 和有效的 --after、--through 日期区间")
    if min(a.top, a.min_samples) < 1 or (a.rising and a.through - a.after < timedelta(days=2)):
        p.error("门槛和排名数量必须为正，连续上涨至少需要两天")
    report = rank(a)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["complete"] else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (KeyError, TypeError, ValueError, OSError) as error:
        sys.exit(f"无法完成查询: {error}")
