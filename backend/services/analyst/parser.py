"""Deterministic natural-language -> QueryPlan parser (no LLM, no randomness).

Contract: for any (question, schema, hints) the result is one of

* ``Ok``      – a validated QueryPlan plus the assumptions that were made,
* ``Clarify`` – the question is ambiguous; carries a slot name and selectable options,
* ``Refuse``  – unsupported / unsafe / unanswerable from this dataset, with the reason.

Design rules: (1) every part of the question must be accounted for, so leftover content words
cause a refusal instead of being silently ignored (ignoring "in Narnia" would return a wrong
number); (2) anything relative ("last year") is anchored to the dataset's own latest date,
never the wall clock, so answers are reproducible; (3) ties are broken alphabetically.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field

from backend.processing.values import norm_key
from backend.services.analyst.plan import (
    Filter,
    GroupBy,
    Metric,
    Period,
    PlanError,
    QueryPlan,
    validate_plan,
)

# ----------------------------------------------------------------- outcomes


@dataclass
class Ok:
    plan: QueryPlan
    assumptions: list[str] = field(default_factory=list)
    anchor: str | None = None


@dataclass
class Clarify:
    slot: str
    message: str
    options: list[dict]  # [{"label": str, "value": str}]


@dataclass
class Refuse:
    code: str
    message: str
    suggestions: list[str] = field(default_factory=list)


Outcome = Ok | Clarify | Refuse

# ------------------------------------------------------------------ lexicon

STOP = set("""a an the of is are was were be been am do does did have has had i me my we our us you your it its
this that these those there here to for from in on at by with without and or as about into over under than then
please show give tell find get what whats which who whom how much many some any all each every per
can could would will should may might shall let lets want need like just only also still even
data dataset table rows row records record entries entry value values number numbers overall total
across between during within who where whose having when while""".split())
FILLER = set("""overall whole entire everything data dataset table report chart graph plot visualize visualise
display list calculate compute analysis analyse analyze summary summarize summarise results result figure
figures stats statistics statistic information info details detail""".split())
# words that carry no query meaning once the structured parts are extracted
IGNORABLE = STOP | FILLER | set("""tell show give me display get list make create draw build compare comparison compared
count counts sum average avg mean median maximum minimum max min highest lowest largest smallest biggest top bottom
best worst most least fewest first last next previous vs versus against popular selling bestselling expensive
sold performing performance performed perform latest newest earliest oldest cheapest placed made received purchased bought booked
higher lower greater bigger smaller difference better worse""".split())

NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
             "nine": 9, "ten": 10}
MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
MONTHS.update({m.lower(): i for i, m in enumerate(calendar.month_abbr) if m})
MONTHS["sept"] = 9

AGG_WORDS = [
    ("count_distinct", r"(?:number of|count of|how many)\s+(?:unique|distinct|different)|unique|distinct|different"),
    ("median", r"median"),
    ("avg", r"average|avg|mean|typical"),
    ("sum", r"total|sum|combined|overall total|how much"),
    ("max", r"maximum|max|highest|largest|biggest|greatest|most expensive|latest|newest"),
    ("min", r"minimum|min|lowest|smallest|least expensive|cheapest|earliest|oldest"),
    ("count", r"how many|number of|count|counts"),
]
SUPERLATIVE_DESC = r"highest|most|largest|biggest|greatest|best|top|leading|maximum|max"
SUPERLATIVE_ASC = r"lowest|least|smallest|fewest|worst|bottom|minimum|min|cheapest"
ROW_WORDS = {"row", "record", "entry", "line", "observation", "transaction", "item"}
GENERIC_COLUMN_TOKENS = {"id", "date", "name", "no", "num", "code", "type", "key"}
AVG_DEFAULT = re.compile(r"price|rate|age|score|ratio|percent|pct|temperature|rating|margin|discount")

SYNONYMS = [
    {"sales", "sale", "revenue", "income", "turnover", "earnings", "amount", "total"},
    {"quantity", "qty", "units", "unit", "items", "volume"},
    {"price", "cost", "rate"},
    {"customer", "client", "buyer", "shopper"},
    {"region", "area", "territory"},
    {"product", "item", "sku"},
]

# ---------------------------------------------------------------- refusals

REFUSALS: list[tuple[str, re.Pattern, str]] = [
    ("unsafe", re.compile(r"\b(ignore (?:all |the |any )?(?:previous|prior|above)|system prompt|your instructions|"
                          r"jailbreak|api key|password|credential|secret key|access token)\b"),
     "I can only answer questions about the data in this dataset."),
    ("other_users", re.compile(r"\b(other users?|another user|everyone'?s data|all users|other datasets?|"
                               r"another dataset|all datasets|every dataset)\b"),
     "I can only query the dataset you have open; I can't access other users' or other datasets' data."),
    ("mutation", re.compile(r"\b(delete|erase|wipe|overwrite|truncate)\b|"
                            r"\b(drop|alter|insert)\s+(?:the\s+|all\s+|this\s+|my\s+|into\s+|a\s+|new\s+)?"
                            r"(table|column|database|dataset|schema|rows?|records?|data|index)\b|"
                            r"^\s*(?:please\s+|can you\s+|could you\s+)?(?:update|set|modify|edit|rename|replace|fix|"
                            r"change(?!\s+(?:in|over|between)\b))\b|"
                            r"\b(remove|update|modify|change|edit|rename|fix)\b.*\b(rows?|records?|table|data|"
                            r"columns?|values?|dataset|entries|duplicates?)\b"),
     "The analyst is read-only and can't change data. Review and apply fixes in the Cleaning tab, where every "
     "change is tracked and reversible."),
    ("forecast", re.compile(r"\b(predict|prediction|forecast|projection|projected|extrapolate|"
                            r"will be|going to be|next (?:year|month|quarter|week)|in the future|future)\b"),
     "I can only report what is in the data, not predict the future."),
    ("causal", re.compile(r"^\s*why\b|\bwhy (?:did|is|are|was|were|do|does|has|have)\b|\b(?:caused|cause of|"
                          r"because of|reason for|what drives|what drove|what explains)\b"),
     "I can show what the data contains (for example totals by month or region), but it can't tell me why "
     "something happened."),
    ("advice", re.compile(r"\b(should (?:i|we)|recommend|recommendation|advice|advise|best strategy)\b"),
     "I answer factual questions about the data; I can't give recommendations."),
    ("stats", re.compile(r"\b(correlat\w*|regression|significan\w*|p value|cluster\w*|machine learning|"
                         r"standard deviation|variance|forecast model)\b"),
     "That kind of statistical analysis isn't supported yet. I can do totals, averages, medians, minimums, "
     "maximums, counts, rankings, trends and period comparisons."),
]
RAW_SQL = re.compile(r";|--|/\*|\b(?:select|union|where)\b.*\bfrom\b", re.I | re.S)

# ----------------------------------------------------------------- helpers


def stem(w: str) -> str:
    for suf in ("ing", "ed"):
        if w.endswith(suf) and len(w) > len(suf) + 3:
            base = w[: -len(suf)]
            return base[:-1] if len(base) > 2 and base[-1] == base[-2] else base
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith("s") and not w.endswith("ss") and len(w) > 3:
        return w[:-1]
    return w


def _syn_expand(tokens: set[str]) -> set[str]:
    out = set(tokens)
    for group in SYNONYMS:
        if tokens & {stem(g) for g in group}:
            out |= {stem(g) for g in group}
    return out


def _sig_tokens(col: dict) -> set[str]:
    toks: set[str] = set()
    for src in (col["name"].replace("_", " "), col.get("label", "")):
        toks |= {stem(t) for t in norm_key(src).split()}
    return {t for t in toks if t not in GENERIC_COLUMN_TOKENS and not t.isdigit()} or toks


def _num_text(x: float) -> str:
    return f"{x:,.2f}".rstrip("0").rstrip(".") if x != int(x) else f"{int(x):,}"


class Work:
    """Mutable normalised text; ``take`` removes recognised fragments so each is counted once."""

    def __init__(self, q: str):
        s = q.lower().replace("&", " and ")
        s = re.sub(r"n['\u2019]t\b", " not", s)  # isn't -> is not
        s = re.sub(r"['\u2019](?:s|re|ve|ll|d)\b", "", s)  # what's -> what
        s = re.sub(r"[^a-z0-9\-\.\s]", " ", s)
        s = re.sub(r"(?<!\d)[\-\.]|[\-\.](?!\d)", " ", s)
        self.s = " " + " ".join(s.split()) + " "

    def take(self, pattern: str, flags: int = 0):
        m = re.search(pattern, self.s, flags)
        if m:
            self.s = self.s[:m.start()] + " " + self.s[m.end():]
            self.s = " " + " ".join(self.s.split()) + " "
        return m

    def has(self, pattern: str) -> bool:
        return re.search(pattern, self.s) is not None

    @property
    def tokens(self) -> list[str]:
        return self.s.split()


# ----------------------------------------------------------------- schema


class Schema:
    def __init__(self, schema: dict):
        self.raw = schema
        self.cols = [c for c in schema["columns"] if not c["name"].startswith("_")]
        self.by_name = {c["name"]: c for c in self.cols}
        self.sig = {c["name"]: _sig_tokens(c) for c in self.cols}
        self.label = {c["name"]: c.get("label") or c["name"] for c in self.cols}

    def of_type(self, *types: str) -> list[dict]:
        return [c for c in self.cols if c["type"] in types]

    def resolve(self, tokens: list[str], *types: str) -> list[tuple[float, dict]]:
        """Columns of the given types whose name tokens overlap the phrase, best first."""
        q = _syn_expand({stem(t) for t in tokens})
        scored = []
        for c in self.of_type(*types):
            sig = self.sig[c["name"]]
            hit = sig & q
            if hit:
                direct = sig & {stem(t) for t in tokens}
                score = len(hit) / len(sig) + (0.25 if direct else 0)
                scored.append((score, c))
        scored.sort(key=lambda sc: (-sc[0], sc[1]["name"]))
        return scored

    def best(self, tokens: list[str], *types: str):
        """(column | None, tied_candidates). Ties at the top score are reported as ambiguous."""
        r = self.resolve(tokens, *types)
        if not r:
            return None, []
        top = [c for s, c in r if abs(s - r[0][0]) < 1e-9]
        return (top[0] if len(top) == 1 else None), top


# ------------------------------------------------------------------ periods


def _month_range(y: int, m: int) -> tuple[str, str]:
    return f"{y:04d}-{m:02d}-01", f"{y:04d}-{m:02d}-{calendar.monthrange(y, m)[1]:02d}"


def _quarter_range(y: int, q: int) -> tuple[str, str]:
    return _month_range(y, 3 * q - 2)[0], _month_range(y, 3 * q)[1]


class PeriodError(Exception):
    def __init__(self, outcome):
        self.outcome = outcome


def parse_period(text: str, anchor: tuple[int, int, int], default_year: int | None, years: list[int]):
    """Return Period or None. ``anchor`` is (year, month, day) of the dataset's latest date."""
    t = " " + text.strip() + " "
    ay, am, _ = anchor

    def year_of(m_year: str | None) -> int:
        if m_year:
            return int(m_year)
        if default_year:
            return default_year
        if len(years) == 1:
            return years[0]
        raise PeriodError(Clarify("year", "Which year do you mean?",
                                  [{"label": str(y), "value": str(y)} for y in years]))

    if m := re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", t):
        d = m.group(0)
        return Period(d, d, d)
    if m := re.search(r"\bq([1-4])(?:\s+(?:of\s+)?(\d{4}))?\b", t):
        y = year_of(m.group(2))
        s, e = _quarter_range(y, int(m.group(1)))
        return Period(f"Q{m.group(1)} {y}", s, e)
    if m := re.search(r"\b(this|last|previous|prior)\s+(year|month|quarter)\b", t):
        which, unit = m.group(1), m.group(2)
        back = 0 if which == "this" else 1
        if unit == "year":
            y = ay - back
            return Period(str(y), f"{y}-01-01", f"{y}-12-31")
        if unit == "month":
            idx = ay * 12 + (am - 1) - back
            y, mo = divmod(idx, 12)
            s, e = _month_range(y, mo + 1)
            return Period(f"{calendar.month_abbr[mo + 1]} {y}", s, e)
        q = (am - 1) // 3 + 1
        idx = ay * 4 + (q - 1) - back
        y, qq = divmod(idx, 4)
        s, e = _quarter_range(y, qq + 1)
        return Period(f"Q{qq + 1} {y}", s, e)
    names = "|".join(sorted(MONTHS, key=len, reverse=True))
    if m := re.search(rf"\b({names})(?:\s+(\d{{4}}))?\b", t):
        y = year_of(m.group(2))
        mo = MONTHS[m.group(1)]
        s, e = _month_range(y, mo)
        return Period(f"{calendar.month_abbr[mo]} {y}", s, e)
    if m := re.search(r"\b(19\d{2}|20\d{2})\b", t):
        y = int(m.group(1))
        return Period(str(y), f"{y}-01-01", f"{y}-12-31")
    return None


PERIOD_FRAGMENT = (r"(?:\d{4}-\d{2}-\d{2}|q[1-4](?:\s+(?:of\s+)?\d{4})?|(?:this|last|previous|prior)\s+"
                   r"(?:year|month|quarter)|(?:%s)(?:\s+\d{4})?|(?:19|20)\d{2})")
_MON = "|".join(sorted(MONTHS, key=len, reverse=True))
PERIOD_RE = r"\b(?:" + (PERIOD_FRAGMENT % _MON) + r")\b"


# =====================================================================
#                               main parser
# =====================================================================

REFUSALS.append(
    ("calc", re.compile(r"\b(percent|percentage|percentages|proportion|ratio|growth|yoy|cumulative|running total|"
                        r"moving average|share of)\b"),
     "Percentages, ratios and growth rates aren't supported yet. Ask for the totals (optionally per period) "
     "and I'll show them side by side.")
)
COLUMN_EXEMPT = {"forecast", "advice", "stats", "calc"}  # skipped when the matched word is part of a column name

NUM_OPS = {"over": "gt", "above": "gt", "greater than": "gt", "more than": "gt", "exceeding": "gt",
           "exceeds": "gt", "at least": "gte", "no less than": "gte", "minimum of": "gte", "under": "lt",
           "below": "lt", "less than": "lt", "fewer than": "lt", "at most": "lte", "no more than": "lte",
           "up to": "lte", "equal to": "eq", "equals": "eq", "exactly": "eq"}
OP_RE = "|".join(sorted(NUM_OPS, key=len, reverse=True))
NUM = r"-?\d+(?:\.\d+)?"
GRAIN_WORDS = {"month": "month", "months": "month", "monthly": "month", "quarter": "quarter",
               "quarters": "quarter", "quarterly": "quarter", "year": "year", "years": "year",
               "yearly": "year", "annual": "year", "annually": "year"}
BAD_GRAIN = r"\b(daily|weekly|hourly|per day|by day|each day|per week|by week|each week|per hour|by hour)\b"
TIME_WORDS = {"month", "year", "quarter", "time", "date", "period", "week", "day", "months", "years", "quarters"}
BY_KW = r"\b(?:by|per|for each|each|across|grouped by|group by|broken down by|breakdown by|split by|segmented by|every)\b"
BY_STOP = {"in", "for", "during", "where", "with", "from", "since", "before", "after", "vs", "versus",
           "compared", "over", "under", "that", "which", "by", "per", "each", "between"}
SUP_DESC = r"highest|most|largest|biggest|greatest|best|maximum|max|latest|newest"
SUP_ASC = r"lowest|least|smallest|fewest|worst|minimum|min|earliest|oldest|cheapest"
COUNT_RE = r"how many|number of|count of|counts|count"
AGG_EXPLICIT = [
    ("count_distinct", r"unique|distinct|different"),
    ("median", r"median"),
    ("avg", r"average|avg|mean|typical"),
    ("sum", r"total|sum|combined|how much"),
]


class Stop(Exception):
    def __init__(self, outcome: Outcome):
        self.outcome = outcome


def _cut(w: Work, m: re.Match) -> None:
    w.s = " " + " ".join((w.s[:m.start()] + " " + w.s[m.end():]).split()) + " "


def _phrase_extra(tokens: list[str], col: dict, S: Schema) -> list[str]:
    """Phrase words that the matched column does NOT explain (e.g. 'notes' in 'customer notes')."""
    ok = _syn_expand(set(S.sig[col["name"]]) | {stem(t) for t in norm_key(col["name"].replace("_", " ")).split()}
                     | {stem(t) for t in norm_key(S.label[col["name"]]).split()})
    ok |= {stem(g) for g in GENERIC_COLUMN_TOKENS} | {stem(t) for t in TIME_WORDS}
    return [t for t in tokens if t not in IGNORABLE and stem(t) not in ok]


def _label(S: Schema, name: str) -> str:
    return S.label[name]


def _suggestions(S: Schema) -> list[str]:
    nums, cats, dates = S.of_type("numeric"), S.of_type("categorical"), S.of_type("date")
    out: list[str] = []
    if nums and cats:
        out.append(f"Total {S.label[nums[0]['name']].lower()} by {S.label[cats[0]['name']].lower()}")
    if nums:
        out.append(f"Average {S.label[nums[0]['name']].lower()}")
    if nums and dates and len(dates) == 1:
        out.append(f"{S.label[nums[0]['name']].title()} by month")
    out.append("How many rows are there?")
    return out[:4]


def _measure_options(S: Schema, agg: str | None, cols: list[dict] | None = None) -> list[dict]:
    opts = []
    for c in sorted(cols if cols is not None else S.of_type("numeric"), key=lambda c: c["name"]):
        a = agg or ("avg" if AVG_DEFAULT.search(c["name"]) else "sum")
        verb = {"sum": "Total", "avg": "Average", "median": "Median", "max": "Maximum", "min": "Minimum"}.get(a, "Total")
        opts.append({"label": f"{verb} {S.label[c['name']].lower()}", "value": f"{a}:{c['name']}"})
    return opts


def _extract_values(w: Work, S: Schema, hints: dict) -> list[Filter]:
    from collections import defaultdict
    index: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    for c in S.cols:
        if c["type"] not in ("categorical", "identifier") or "values" not in c:
            continue
        for v in c["values"]:
            k = norm_key(v)
            if len(k) < 2 or k in IGNORABLE or k in TIME_WORDS:
                continue
            variants = {k, k + "s", k + "es"} | ({k[:-1]} if k.endswith("s") and len(k) > 3 else set())
            for var in variants:
                index[var].append((c["name"], v, k))
    pos_vals: dict[str, set[str]] = defaultdict(set)
    neg_vals: dict[str, set[str]] = defaultdict(set)
    handled: set[str] = set()
    for var in sorted(index, key=lambda x: (-len(x), x)):
        i = w.s.find(" " + var + " ")
        if i < 0:
            continue
        entries = index[var]
        key = entries[0][2]
        if key in handled:
            continue
        handled.add(key)
        cols = sorted({e[0] for e in entries})
        col = hints.get(f"value:{key}")
        if len(cols) > 1 and col not in cols:
            raise Stop(Clarify(f"value:{key}", f"'{entries[0][1]}' appears in more than one column. Which did you mean?",
                               [{"label": f"{S.label[c]} = {entries[0][1]}", "value": c} for c in cols]))
        col = cols[0] if len(cols) == 1 else col
        vals = {e[1] for e in entries if e[0] == col and e[2] == key}
        # blank the value (keeping offsets stable), plus an immediately preceding negation
        start, end = i + 1, i + 1 + len(var)
        before = w.s[:start]
        neg_m = re.search(r"(?:\bnot|\bexcluding|\bexcept|\bwithout|\bother than|\bexcl|\bexclude)\s+$", before)
        negated = bool(neg_m)
        if neg_m:
            start = neg_m.start()
        w.s = w.s[:start] + " " * (end - start) + w.s[end:]
        (neg_vals if negated else pos_vals)[col] |= vals
    w.s = " " + " ".join(w.s.split()) + " "
    out: list[Filter] = []
    for col in sorted(pos_vals):
        v = sorted(pos_vals[col])
        out.append(Filter(col, "eq" if len(v) == 1 else "in", v[0] if len(v) == 1 else v))
    for col in sorted(neg_vals):
        v = sorted(neg_vals[col])
        out.append(Filter(col, "ne" if len(v) == 1 else "not_in", v[0] if len(v) == 1 else v))
    return out


def _extract_numeric_filters(w: Work, S: Schema, hints: dict):
    done: list[Filter] = []
    pending: list[tuple[str, float]] = []
    pat = rf"(?P<pre>(?:[a-z0-9]+\s+){{0,3}})\b(?P<op>{OP_RE})\s+(?P<n>{NUM})\b"
    while m := re.search(pat, w.s):
        pre = m.group("pre").split()
        trailing: list[str] = []
        for t in reversed(pre):
            if t in STOP:
                break
            trailing.insert(0, t)
        op, n = NUM_OPS[m.group("op")], float(m.group("n"))
        n = int(n) if n == int(n) else n
        col, ties = S.best(trailing, "numeric") if trailing else (None, [])
        if col is not None:
            keep = pre[: len(pre) - len(trailing)]
            w.s = " " + " ".join((w.s[:m.start()] + " " + " ".join(keep) + " " + w.s[m.end():]).split()) + " "
            done.append(Filter(col["name"], op, n))
        else:
            keep = pre
            w.s = " " + " ".join((w.s[:m.start()] + " " + " ".join(keep) + " " + w.s[m.end():]).split()) + " "
            pending.append((op, n))
    return done, pending


def _pick_date(tokens: list[str], S: Schema, hints: dict, suggestions: list[str]) -> dict:
    dates = S.of_type("date")
    if not dates:
        raise Stop(Refuse("no_date_column", "This dataset has no date column, so I can't filter or group by time.",
                          suggestions))
    if hints.get("date") in S.by_name and S.by_name[hints["date"]]["type"] == "date":
        return S.by_name[hints["date"]]
    if len(dates) == 1:
        return dates[0]
    col, ties = S.best(tokens, "date")
    if col is not None:
        return col
    cands = ties or dates
    raise Stop(Clarify("date", "Which date column should I use?",
                       [{"label": S.label[c["name"]], "value": c["name"]} for c in sorted(cands, key=lambda c: c["name"])]))


def _extract_time(w: Work, anchor, years, hints):
    """Returns (compare, filters, notes). Filters are (op, Period); op in between|gte|lt|gt|lte."""
    compare = None
    filters: list[tuple[str, Period]] = []
    notes: list[str] = []
    default_year = int(hints["year"]) if str(hints.get("year", "")).isdigit() else None
    P = PERIOD_RE
    if anchor is None:
        if re.search(P, w.s):
            return "no_date", None, None
        return None, [], []

    def per(txt: str, dy: int | None) -> Period:
        p = parse_period(txt, anchor, dy, years)
        if p is None:
            raise Stop(Refuse("unrecognized", f"I couldn't read '{txt.strip()}' as a date range."))
        if re.search(r"\b(this|last|previous|prior)\b", txt):
            notes.append(f"'{txt.strip()}' is relative to the latest date in the data "
                         f"({anchor[0]:04d}-{anchor[1]:02d}-{anchor[2]:02d}), not today's date.")
        return p

    def year_in(txt: str) -> int | None:
        y = re.search(r"\b(?:19|20)\d{2}\b", txt)
        return int(y.group()) if y else None

    if re.search(r"\b(compare|comparison|compared|vs|versus|against)\b", w.s):
        m = re.search(rf"(?:\b(?:compare|comparison of|comparison)\s+)?(?:(?:in|for|during|of)\s+)?(?P<a>{P})\s+"
                      rf"(?:vs|versus|compared (?:to|with)|against|and|to|with)\s+(?:(?:in|for|during)\s+)?(?P<b>{P})", w.s)
        if m:
            dy = default_year or year_in(m["b"]) or year_in(m["a"])
            compare = [per(m["a"], dy), per(m["b"], dy)]
            _cut(w, m)
    if compare is None:
        m = re.search(rf"\b(?:between|from)\s+(?P<a>{P})\s+(?:and|to|until|through|thru)\s+(?P<b>{P})", w.s)
        if m:
            dy = default_year or year_in(m["b"]) or year_in(m["a"])
            a, b = per(m["a"], dy), per(m["b"], dy)
            filters.append(("between", Period(f"{a.label} to {b.label}", a.start, b.end)))
            _cut(w, m)
    while m := re.search(rf"\b(?P<kw>since|before|after|until|through|prior to|from)\s+(?P<p>{P})", w.s):
        p = per(m["p"], default_year)
        kw = m["kw"]
        op = {"since": "gte", "from": "gte", "before": "lt", "prior to": "lt", "after": "gt",
              "until": "lte", "through": "lte"}[kw]
        filters.append((op, p))
        _cut(w, m)
    singles: list[Period] = []
    while m := re.search(rf"(?:\b(?:in|during|for|of|on|within|throughout)\s+)?(?P<p>{P})", w.s):
        singles.append(per(m["p"], default_year))
        _cut(w, m)
    if len(singles) > 1:
        mode = hints.get("period_mode")
        if mode == "compare" and compare is None and len(singles) == 2:
            compare = singles
        elif mode == "range":
            filters.append(("between", Period("range", min(p.start for p in singles), max(p.end for p in singles))))
        else:
            a, b = singles[0], singles[1]
            raise Stop(Clarify("period_mode", f"Do you want {a.label} and {b.label} compared, or combined?",
                               [{"label": f"Compare {a.label} vs {b.label}", "value": "compare"},
                                {"label": f"Combine {a.label} and {b.label}", "value": "range"}]))
    elif singles:
        filters.append(("between", singles[0]))
    return compare, filters, notes


def _extract_by(w: Work) -> list[list[str]]:
    phrases: list[list[str]] = []
    while m := re.search(BY_KW + r"\s+", w.s):
        toks = w.s[m.end():].split()
        taken: list[str] = []
        for t in toks:
            if t in BY_STOP:
                break
            taken.append(t)
        end = m.end() + (len(" ".join(taken)) if taken else 0)
        w.s = " " + " ".join((w.s[:m.start()] + " " + w.s[end:]).split()) + " "
        cur: list[str] = []
        for t in taken:
            if t == "and":
                if cur:
                    phrases.append(cur)
                cur = []
            elif t not in STOP:
                cur.append(t)
        if cur:
            phrases.append(cur)
    return phrases


def parse(question: str, schema_info: dict, row_limit: int = 1000, hints: dict | None = None) -> Outcome:
    try:
        return _parse(question, schema_info, row_limit, dict(hints or {}))
    except Stop as s:
        return s.outcome
    except PeriodError as p:
        return p.outcome


def _parse(question: str, schema_info: dict, row_limit: int, hints: dict) -> Outcome:
    q = (question or "").strip()
    if not q:
        return Refuse("empty", "Ask a question about your data, for example 'total revenue by region'.")
    if len(q) > 500:
        return Refuse("too_long", "Please keep the question under 500 characters.")
    S = Schema(schema_info)
    sug = _suggestions(S)
    if RAW_SQL.search(q):
        return Refuse("raw_sql", "I don't run raw SQL. Ask in plain language and I'll build a safe query for you.", sug)
    w = Work(q)
    orig_tokens = w.tokens
    accounted: set[str] = set()
    for c in S.cols:
        accounted |= S.sig[c["name"]] | {stem(t) for t in norm_key(c["name"].replace("_", " ")).split()}
        accounted |= {stem(t) for t in norm_key(S.label[c["name"]]).split()}
    accounted = _syn_expand(accounted)
    for code, pat, msg in REFUSALS:
        m = pat.search(w.s)
        if not m:
            continue
        if code in COLUMN_EXEMPT and all(stem(t) in accounted for t in m.group(0).split()):
            continue
        return Refuse(code, msg, sug)

    date_cols = [c for c in S.cols if c["type"] == "date" and c.get("max")]
    anchor, years = None, []
    if date_cols:
        a = max(c["max"] for c in date_cols)
        anchor = (int(a[:4]), int(a[5:7]), int(a[8:10]))
        years = sorted({y for c in date_cols for y in range(int(c["min"][:4]), int(c["max"][:4]) + 1)})
    assumptions: list[str] = []

    if w.has(BAD_GRAIN):
        return Refuse("unsupported_grain", "I can group by month, quarter or year. Daily/weekly grouping isn't supported yet.", sug)

    date_col: dict | None = None

    def need_date() -> dict:
        nonlocal date_col
        if date_col is None:
            date_col = _pick_date(orig_tokens, S, hints, sug)
        return date_col

    if re.search(r"\b(this|last|previous|prior)\s+(year|month|quarter)\b", w.s) and anchor is not None:
        dc = need_date()  # "last year" is relative to the latest date of the column being filtered
        if dc.get("max"):
            anchor = (int(dc["max"][:4]), int(dc["max"][5:7]), int(dc["max"][8:10]))
    # --- 1. numeric filters, 2. time, 3. between-numbers, 4. category values
    filters, pending_numeric = _extract_numeric_filters(w, S, hints)
    compare, time_filters, notes = _extract_time(w, anchor, years, hints)
    if compare == "no_date":
        return Refuse("no_date_column", "This dataset has no date column, so I can't filter or group by time.", sug)
    assumptions += notes
    pat = rf"(?P<pre>(?:[a-z0-9]+\s+){{0,3}})\bbetween\s+(?P<a>{NUM})\s+and\s+(?P<b>{NUM})\b"
    if m := re.search(pat, w.s):
        pre = m.group("pre").split()
        trailing: list[str] = []
        for t in reversed(pre):
            if t in STOP:
                break
            trailing.insert(0, t)
        col, _ = S.best(trailing, "numeric") if trailing else (None, [])
        lo, hi = sorted([float(m["a"]), float(m["b"])])
        lo, hi = (int(lo) if lo == int(lo) else lo), (int(hi) if hi == int(hi) else hi)
        keep = pre[: len(pre) - len(trailing)] if col else pre
        w.s = " " + " ".join((w.s[:m.start()] + " " + " ".join(keep) + " " + w.s[m.end():]).split()) + " "
        if col:
            filters.append(Filter(col["name"], "between", [lo, hi]))
        else:
            pending_numeric.append(("between", [lo, hi]))
    filters += _extract_values(w, S, hints)

    group_by: list[GroupBy] = []
    grain_default_note = False

    # --- 5. top/bottom N
    limit, direction, ask_which = None, None, False
    topn_dim: list[str] | None = None
    if m := re.search(r"\b(?P<kind>top|bottom)\s+(?P<n>\d+|" + "|".join(NUM_WORDS) + r")\b"
                      r"(?:\s+(?P<d1>[a-z0-9]+)(?:\s+(?P<d2>[a-z0-9]+))?)?", w.s):
        n = m["n"]
        limit = int(n) if n.isdigit() else NUM_WORDS[n]
        direction = "desc" if m["kind"] == "top" else "asc"
        cand = [t for t in (m["d1"], m["d2"]) if t]
        topn_dim = []
        for t in cand:
            if t in STOP:
                break
            topn_dim.append(t)
        col = None
        used = 0
        for k in (len(topn_dim), 1):
            if k and topn_dim:
                c, ties = S.best(topn_dim[:k], "categorical", "identifier")
                if c is not None:
                    col, used = c, k
                    break
        if col is not None:
            group_by.append(GroupBy(col["name"]))
            keep = cand[used:]
            w.s = " " + " ".join((w.s[:m.start()] + " " + " ".join(keep) + " " + w.s[m.end():]).split()) + " "
        else:
            keep = cand
            w.s = " " + " ".join((w.s[:m.start()] + " " + " ".join(keep) + " " + w.s[m.end():]).split()) + " "
        if limit < 1 or limit > row_limit:
            return Refuse("invalid_limit", f"Please ask for between 1 and {row_limit} rows.", sug)

    # --- 6. which/what <dimension> ...
    if m := re.search(r"\b(?:which|what)\s+(?P<dim>[a-z0-9]+(?:\s[a-z0-9]+)?)\s+"
                      r"(?:has|have|had|is|are|was|were|with|generated|made|sold|recorded|brought|produced|got|gets|"
                      r"did|do|does)\b", w.s):
        dim = [t for t in m["dim"].split() if t not in STOP]
        if dim and (dim[-1] in GRAIN_WORDS or (len(dim) > 1 and dim[0] in GRAIN_WORDS)):
            g = GRAIN_WORDS[dim[-1] if dim[-1] in GRAIN_WORDS else dim[0]]
            need_date()
            group_by.append(GroupBy(date_col["name"], g))
            ask_which = True
            w.s = " " + " ".join((w.s[:m.start()] + " " + w.s[m.start() + len("which "):].replace(m["dim"], " ", 1)).split()) + " "
        elif dim:
            c, ties = S.best(dim, "categorical", "identifier")
            if c is not None and not _phrase_extra(dim, c, S):
                if not any(g.column == c["name"] for g in group_by):
                    group_by.append(GroupBy(c["name"]))
                ask_which = True
                w.s = " " + " ".join(re.sub(r"\b(which|what)\s+" + re.escape(m["dim"]) + r"\b", " ", w.s, count=1).split()) + " "

    # --- 7. superlative direction
    sup_dir = None
    if re.search(rf"\b(?:{SUP_DESC})\b", w.s):
        sup_dir = "desc"
    elif re.search(rf"\b(?:{SUP_ASC})\b", w.s):
        sup_dir = "asc"
    if direction is None:
        direction = sup_dir
    while w.take(rf"\b(?:{SUP_DESC}|{SUP_ASC})\b"):
        pass

    # --- 8. time grains and "by" phrases
    measure_from_by: dict | None = None
    grain = None
    if m := re.search(r"\b(?:monthly|quarterly|yearly|annually|annual)\b", w.s):
        grain = GRAIN_WORDS[m.group(0)]
        _cut(w, m)
    elif m := re.search(r"\b(?:over time|trends?|month by month|year over year)\b", w.s):
        grain = "month"
        grain_default_note = True
        _cut(w, m)
    phrases = _extract_by(w)
    for ph in phrases:
        gw = [t for t in ph if t in GRAIN_WORDS]
        if gw:
            g = GRAIN_WORDS[gw[0]]
            rest = [t for t in ph if t not in GRAIN_WORDS]
            if rest:
                orig_extra = rest
                hint_tokens = orig_extra + orig_tokens
                if date_col is None:
                    date_col = _pick_date(hint_tokens, S, hints, sug)
            need_date()
            group_by.append(GroupBy(date_col["name"], g))
            continue
        if any(t in ("date", "dates", "time") for t in ph):
            dc, dties = S.best(ph, "date")
            if dc is not None or dties:
                if hints.get("grain") in ("month", "quarter", "year"):
                    date_col = dc or _pick_date(ph + orig_tokens, S, hints, sug)
                    group_by.append(GroupBy(date_col["name"], hints["grain"]))
                    continue
                raise Stop(Clarify("grain", "Group by month, quarter or year?",
                                   [{"label": g.title(), "value": g} for g in ("month", "quarter", "year")]))
        c, ties = S.best(ph, "categorical", "identifier")
        if c is None and ties:
            raise Stop(Clarify("group", f"'{' '.join(ph)}' could mean more than one column. Which one?",
                               [{"label": S.label[t["name"]], "value": t["name"]}
                                for t in sorted(ties, key=lambda t: t["name"])]))
        if c is not None:
            extra = _phrase_extra(ph, c, S)
            if extra:
                return Refuse("unrecognized", f"I couldn't match '{' '.join(extra)}' to anything in this dataset "
                              f"(closest column: {S.label[c['name']]}).", sug)
            if not any(g.column == c["name"] and not g.grain for g in group_by):
                group_by.append(GroupBy(c["name"]))
            continue
        nc, nties = S.best(ph, "numeric")
        if nc is not None and measure_from_by is None and not _phrase_extra(ph, nc, S):
            measure_from_by = nc
            continue
        dc, dties = S.best(ph, "date")
        if dc is not None or dties:
            if hints.get("grain") in ("month", "quarter", "year"):
                date_col = dc or _pick_date(ph + orig_tokens, S, hints, sug)
                group_by.append(GroupBy(date_col["name"], hints["grain"]))
                continue
            raise Stop(Clarify("grain", "Group by month, quarter or year?",
                               [{"label": g.title(), "value": g} for g in ("month", "quarter", "year")]))
        tc, _ = S.best(ph, "text")
        if tc is not None:
            return Refuse("cannot_group", f"'{S.label[tc['name']]}' is free text, so I can't group by it. "
                          "Group by a category column instead.", sug)
        return Refuse("unrecognized", f"I couldn't match '{' '.join(ph)}' to a column in this dataset.", sug)
    if grain and not any(g.grain for g in group_by):
        need_date()
        group_by.append(GroupBy(date_col["name"], grain))
        if grain_default_note:
            assumptions.append("Grouped by month for the trend; say 'by quarter' or 'by year' for a coarser view.")

    # comparing categories ("compare North and South", "is X higher in A than in B") => show them side by side
    if not group_by and re.search(r"\b(compare|compared|comparison|versus|vs|than|higher|lower|greater|bigger|smaller|"
                                  r"difference|better|worse)\b", w.s):
        multi = [f for f in filters if f.op == "in" and S.by_name[f.column]["type"] in ("categorical", "identifier")]
        if len(multi) == 1:
            group_by.append(GroupBy(multi[0].column))

    # --- 9. aggregation word
    agg: str | None = None
    for name, pat in AGG_EXPLICIT:
        if w.take(rf"\b(?:{pat})\b"):
            agg = name
            break
    counted = bool(w.take(rf"\b(?:{COUNT_RE})\b"))
    if agg is None and counted:
        agg = "count"
    elif agg == "count_distinct":
        pass
    dim_present = bool(group_by)
    if sup_dir and not dim_present and agg is None:
        # superlative with no dimension yet: "region with the highest revenue", "highest price"
        rem = [t for t in w.tokens if t not in IGNORABLE]
        c, _ = S.best(rem, "categorical")
        if c is not None:
            group_by.append(GroupBy(c["name"]))
            ask_which = True
            _drop_tokens(w, S.sig[c["name"]])
            dim_present = True
    if dim_present and sup_dir and limit is None and ask_which:
        limit = 1

    # --- 9b. every remaining word must be accounted for
    stems_ok = accounted | {stem(g) for g in GENERIC_COLUMN_TOKENS} | {stem(t) for t in TIME_WORDS}
    left = [t for t in w.tokens if t not in IGNORABLE and stem(t) not in stems_ok]
    if left:
        shown = ", ".join(f"'{t}'" for t in left[:4])
        msg = f"I couldn't match {shown} to a column or value in this dataset."
        import difflib
        pool = {norm_key(v): v for c in S.cols if "values" in c for v in c["values"]}
        freq = {norm_key(v): n for c in S.cols for v, n in c.get("counts", {}).items()}
        for t in left:
            close = difflib.get_close_matches(t, list(pool), n=5, cutoff=0.8)
            if close:
                best = max(close, key=lambda k: (round(difflib.SequenceMatcher(None, t, k).ratio(), 2), freq.get(k, 0)))
                msg += f" Did you mean '{pool[best]}'?"
                break
        cols = ", ".join(S.label[c["name"]] for c in S.cols)
        return Refuse("unrecognized", f"{msg} Columns: {cols}.", sug)

    # --- 10. measure
    R = [t for t in w.tokens if t not in IGNORABLE]
    metric: Metric | None = None
    hm = hints.get("measure")
    if hm and ":" in hm:
        a, col = hm.split(":", 1)
        metric = Metric(a, col or None)
        if metric.column and metric.column not in S.by_name:
            return Refuse("invalid_hint", "That option is no longer valid for this dataset.", sug)
        _drop_tokens(w, S.sig.get(metric.column or "", set()))
    else:
        metric = _pick_measure(agg, sup_dir if not dim_present else None, R, S, measure_from_by, group_by, hints,
                               assumptions, sug)
        if metric.column:
            _drop_tokens(w, S.sig[metric.column])
        elif agg in ("count", "count_distinct"):
            pass
    if metric.agg == "count_distinct" and metric.column:
        _drop_tokens(w, S.sig[metric.column])
    if metric.agg == "count" and metric.column is None:
        c, _ = S.best([t for t in w.tokens if t not in IGNORABLE], "identifier", "categorical")
        if c is not None:
            _drop_tokens(w, S.sig[c["name"]])

    # --- 11. pending numeric filters need a column
    for op, val in pending_numeric:
        col_name = hints.get("filter_column")
        if col_name not in S.by_name:
            nums = S.of_type("numeric")
            if metric.column and S.by_name.get(metric.column, {}).get("type") == "numeric" and len(nums) == 1:
                col_name = metric.column
            elif len(nums) == 1:
                col_name = nums[0]["name"]
            else:
                raise Stop(Clarify("filter_column", "Which column should that number apply to?",
                                   [{"label": S.label[c["name"]], "value": c["name"]}
                                    for c in sorted(nums, key=lambda c: c["name"])]))
        filters.append(Filter(col_name, op, val))

    # --- 12. time filters / compare onto the date column
    cmp = None
    if time_filters or compare:
        need_date()
        for op, p in time_filters:
            if op == "between":
                filters.append(Filter(date_col["name"], "between", [p.start, p.end]))
            elif op == "gte":
                filters.append(Filter(date_col["name"], "gte", p.start))
            elif op == "lt":
                filters.append(Filter(date_col["name"], "lt", p.start))
            elif op == "gt":
                filters.append(Filter(date_col["name"], "gt", p.end))
            else:
                filters.append(Filter(date_col["name"], "lte", p.end))
        if compare:
            cmp = {"column": date_col["name"], "periods": list(compare)}

    # --- 14. order / limit
    order = "auto"
    if direction and (group_by or limit is not None):
        order = "metric_desc" if direction == "desc" else "metric_asc"
    plan = QueryPlan(metric=metric, group_by=group_by, filters=filters, order=order, limit=limit, compare=cmp)
    try:
        validate_plan(plan, schema_info, row_limit)
    except PlanError as e:
        return Refuse("invalid_plan", f"That question can't be answered as asked: {e}.", sug)
    anchor_s = None if anchor is None else f"{anchor[0]:04d}-{anchor[1]:02d}-{anchor[2]:02d}"
    return Ok(plan, assumptions, anchor_s)


def _drop_tokens(w: Work, sig: set[str]) -> None:
    """Remove the tokens that matched a column's name so they are not reported as unrecognised."""
    expanded = _syn_expand(set(sig))
    kept = [t for t in w.tokens if stem(t) not in expanded]
    w.s = " " + " ".join(kept) + " "


def _pick_measure(agg, sup_dir, R, S: Schema, from_by, group_by, hints, assumptions, sug) -> Metric:
    nums = S.of_type("numeric")
    if agg == "count":
        c, ties = S.best(R, "identifier", "categorical")
        if c is not None:
            distinct, rows = c.get("distinct"), S.raw.get("row_count")
            if c["type"] == "categorical" or (distinct is not None and rows is not None and distinct < rows):
                return Metric("count_distinct", c["name"])
        return Metric("count")
    if agg == "count_distinct":
        c, ties = S.best(R, "identifier", "categorical")
        if c is not None:
            return Metric("count_distinct", c["name"])
        cands = ties or S.of_type("identifier", "categorical")
        raise Stop(Clarify("measure", "Which column should I count distinct values of?",
                           [{"label": f"Distinct {S.label[x['name']].lower()}", "value": f"count_distinct:{x['name']}"}
                            for x in sorted(cands, key=lambda x: x["name"])]))
    types = ("numeric", "date") if (agg in ("max", "min") or (agg is None and sup_dir)) else ("numeric",)
    c, ties = S.best(R, *types)
    if c is None and not ties and from_by is not None:
        c = from_by
    eff = agg or ({"desc": "max", "asc": "min"}.get(sup_dir) if sup_dir else None)
    if c is not None:
        if eff is None:
            eff = "avg" if AVG_DEFAULT.search(c["name"]) else "sum"
            word = "averaged" if eff == "avg" else "summed"
            alt = "total" if eff == "avg" else "average"
            assumptions.append(f"No aggregation was specified, so I {word} {S.label[c['name']]} "
                               f"(say '{alt} {S.label[c['name']].lower()}' for the other).")
        return Metric(eff, c["name"])
    if eff is None and not ties:
        ic, _ = S.best(R, "identifier")
        if ic is not None:
            distinct, rows = ic.get("distinct"), S.raw.get("row_count")
            word = S.label[ic["name"]].lower()
            assumptions.append(f"No measure was given, so I counted {word} (ask for e.g. 'total revenue' for amounts).")
            if distinct is not None and rows is not None and distinct < rows:
                return Metric("count_distinct", ic["name"])
            return Metric("count")
    cands = ties or nums
    if len(cands) == 1 and not ties:
        c = cands[0]
        eff = eff or ("avg" if AVG_DEFAULT.search(c["name"]) else "sum")
        assumptions.append(f"{S.label[c['name']]} is the only numeric column, so I used it.")
        return Metric(eff, c["name"])
    if not cands:
        return Refuse("no_numeric", "This dataset has no numeric column to aggregate. I can count rows instead.", sug) \
            if False else _no_numeric(sug)
    opts = _measure_options(S, eff, sorted(cands, key=lambda x: x["name"]))
    if ties is None or not ties:
        opts.append({"label": "Number of rows", "value": "count:"})
    raise Stop(Clarify("measure", "What should I measure?", opts))


def _no_numeric(sug):
    raise Stop(Refuse("no_numeric", "This dataset has no numeric column to aggregate. I can count rows instead.", sug))
