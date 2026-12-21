from backend.config import Settings
from backend.processing.dates import resolve_column
from backend.processing.detectors import analyze
from backend.processing.ingest import parse_upload
from backend.processing.values import is_missing, norm_key, parse_number
from backend.tests.conftest import SMALL_CSV

S = Settings(env="test", database_url="sqlite://", secret_key="x")


def test_parse_number_variants():
    assert parse_number("$1,200.50") == 1200.5
    assert parse_number("(300)") == -300
    assert parse_number("12%") == 12
    assert parse_number("-5") == -5
    assert parse_number("1e3") == 1000
    assert parse_number("abc") is None
    assert parse_number("1,2,3") is None


def test_missing_tokens():
    assert all(is_missing(v) for v in ["", " ", "N/A", "null", "NaN", "-", None])
    assert not is_missing("0")


def test_norm_key_ignores_case_accents_punctuation():
    assert norm_key("  Café-Au  Lait ") == norm_key("cafe au lait")


def test_date_column_evidence_resolves_ambiguity():
    res = resolve_column(["15/02/2024", "01/06/2024"])
    assert [r.iso for r in res] == ["2024-02-15", "2024-06-01"]  # day-first proven by "15"
    assert res[1].status == "normalized" and res[1].confidence > 0.9
    res = resolve_column(["02/15/2024", "01/06/2024"])
    assert [r.iso for r in res] == ["2024-02-15", "2024-01-06"]  # month-first proven by "15"


def test_date_without_evidence_is_flagged_ambiguous():
    (r,) = resolve_column(["01/06/2024"])
    assert r.status == "ambiguous" and r.confidence < 0.7


def test_invalid_calendar_dates_are_not_guessed():
    (r,) = resolve_column(["2024-02-30"])
    assert r.iso is None and r.status == "invalid"


def test_named_month_formats():
    res = resolve_column(["Jan 7, 2024", "7 Jan 2024", "2024-01-07", "7-Jan-24"])
    assert {r.iso for r in res} == {"2024-01-07"}


def test_analysis_of_small_file():
    parsed = parse_upload(SMALL_CSV.encode(), "x.csv", S)
    a = analyze(parsed.frame, S)
    kinds = [c.kind for c in a.changes]
    assert kinds.count("duplicate_row") == 1
    dup = next(c for c in a.changes if c.kind == "duplicate_row")
    assert dup.row_id == 3 and dup.confidence == 1.0  # the later copy is proposed, never the original
    assert kinds.count("date_format") == 4  # rows 2, 3, 6, 8; the ISO ones are left alone
    assert kinds.count("number_format") == 1
    assert kinds.count("category_variant") == 1  # "north" -> "North"
    assert kinds.count("missing_value") == 2  # blank quantity and the "N/A" revenue
    # nothing was mutated
    assert parsed.frame.loc[1, "order_date"] == "01/06/2024"


def test_outliers_need_enough_values_and_use_iqr():
    rows = "\n".join(f"{i},{10 + i % 5}" for i in range(40)) + "\n99,5000\n"
    parsed = parse_upload(("k,amount\n" + rows).encode(), "x.csv", S)
    a = analyze(parsed.frame, S)
    out = [c for c in a.changes if c.kind == "outlier"]
    assert len(out) == 1 and out[0].old_value == "5000"
    small = parse_upload(b"k,amount\n1,10\n2,11\n3,5000\n", "x.csv", S)
    assert not [c for c in analyze(small.frame, S).changes if c.kind == "outlier"]


def test_fuzzy_category_merge_is_conservative():
    vals = ["North"] * 30 + ["South"] * 30 + ["Nort"]
    csv = "region,amount\n" + "\n".join(f"{v},{i}" for i, v in enumerate(vals))
    a = analyze(parse_upload(csv.encode(), "x.csv", S).frame, S)
    cv = [c for c in a.changes if c.kind == "category_variant"]
    assert [(c.old_value, c.new_value) for c in cv] == [("Nort", "North")]
    assert cv[0].confidence < 0.9  # fuzzy merges are never high-confidence
    # two equally common spellings are NOT merged
    csv = "region,amount\n" + "\n".join(f"{v},{i}" for i, v in enumerate(["North"] * 20 + ["Norht"] * 20))
    a = analyze(parse_upload(csv.encode(), "x.csv", S).frame, S)
    assert not [c for c in a.changes if c.kind == "category_variant"]
