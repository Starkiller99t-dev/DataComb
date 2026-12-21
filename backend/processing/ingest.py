"""Upload validation and parsing. Only CSV and XLSX are accepted.

Validation is layered: extension allow-list, size cap (enforced while streaming in the API),
content sniffing (zip signature for xlsx; no NUL bytes + decodable text for csv), a zip-bomb
guard for xlsx, then row/column caps after parsing. Files are parsed, never executed:
openpyxl is used with formulas left unevaluated and macros (xlsm) are rejected by extension.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from dataclasses import dataclass

import pandas as pd

from backend.config import Settings

ALLOWED_EXTENSIONS = {".csv": "csv", ".xlsx": "xlsx"}
ZIP_MAGIC = b"PK\x03\x04"


class IngestError(ValueError):
    """Raised with a message that is safe to show to the user."""

    def __init__(self, message: str, code: str = "invalid_file"):
        super().__init__(message)
        self.code = code


@dataclass
class ParsedUpload:
    frame: pd.DataFrame  # string cells, index = 0-based row id, safe column names
    columns: list[dict]  # [{name, label}]


def file_type_for(filename: str) -> str:
    name = (filename or "").lower()
    for ext, kind in ALLOWED_EXTENSIONS.items():
        if name.endswith(ext):
            return kind
    raise IngestError("Only .csv and .xlsx files are accepted.", "unsupported_type")


def sniff(content: bytes, kind: str, settings: Settings) -> None:
    if not content:
        raise IngestError("The file is empty.", "empty_file")
    if kind == "xlsx":
        if not content.startswith(ZIP_MAGIC):
            raise IngestError("This file is not a valid .xlsx workbook.", "content_mismatch")
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as zf:
                total = sum(i.file_size for i in zf.infolist())
                if total > settings.max_unzipped_bytes:
                    raise IngestError("The workbook expands to too much data.", "too_large")
                names = {i.filename for i in zf.infolist()}
        except zipfile.BadZipFile as e:
            raise IngestError("This file is not a valid .xlsx workbook.", "content_mismatch") from e
        if "xl/workbook.xml" not in names:
            raise IngestError("This file is not a valid .xlsx workbook.", "content_mismatch")
        if "xl/vbaProject.bin" in names:
            raise IngestError("Workbooks containing macros are not accepted.", "unsupported_type")
    else:
        head = content[:65536]
        if b"\x00" in head or head.startswith(ZIP_MAGIC) or head.startswith(b"%PDF"):
            raise IngestError("This file does not look like a CSV text file.", "content_mismatch")


def _safe_names(headers: list[str]) -> list[dict]:
    out, used = [], set()
    for i, h in enumerate(headers):
        label = str(h).strip() or f"column {i + 1}"
        base = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_") or f"column_{i + 1}"
        if base[0].isdigit():
            base = f"c_{base}"
        base = base[:60]
        name, n = base, 2
        while name in used:
            name, n = f"{base}_{n}", n + 1
        used.add(name)
        out.append({"name": name, "label": label})
    return out


def _read_csv(content: bytes, max_rows: int) -> pd.DataFrame:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            text = content.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:  # pragma: no cover - cp1252 decodes almost anything
        raise IngestError("Could not decode the file as text.", "bad_encoding")
    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|")
        sep = dialect.delimiter
    except csv.Error:
        sep = ","
    try:
        return pd.read_csv(
            io.StringIO(text), sep=sep, dtype=str, keep_default_na=False,
            nrows=max_rows + 1, skipinitialspace=False,
        )
    except (pd.errors.ParserError, pd.errors.EmptyDataError) as e:
        raise IngestError(f"The CSV could not be parsed: {str(e)[:120]}", "parse_error") from e


def _read_xlsx(content: bytes, max_rows: int) -> pd.DataFrame:
    try:
        df = pd.read_excel(io.BytesIO(content), sheet_name=0, dtype=str, keep_default_na=False,
                           nrows=max_rows + 1, engine="openpyxl")
    except Exception as e:  # openpyxl raises many types for corrupt files
        raise IngestError("The workbook could not be read.", "parse_error") from e
    return df.replace(r" 00:00:00$", "", regex=True)


def parse_upload(content: bytes, filename: str, settings: Settings) -> ParsedUpload:
    kind = file_type_for(filename)
    sniff(content, kind, settings)
    df = _read_csv(content, settings.max_rows) if kind == "csv" else _read_xlsx(content, settings.max_rows)
    if df.shape[1] == 0 or df.shape[0] == 0:
        raise IngestError("The file has no data rows.", "empty_file")
    if df.shape[0] > settings.max_rows:
        raise IngestError(f"The file has more than {settings.max_rows:,} rows.", "too_large")
    if df.shape[1] > settings.max_columns:
        raise IngestError(f"The file has more than {settings.max_columns} columns.", "too_large")
    cols = _safe_names([str(c) for c in df.columns])
    df.columns = [c["name"] for c in cols]
    df = df.astype(str).apply(lambda s: s.str.strip("\r\n"))
    df = df.loc[~(df.apply(lambda s: s.str.strip() == "").all(axis=1))].reset_index(drop=True)
    if df.empty:
        raise IngestError("The file has no data rows.", "empty_file")
    df.index.name = "_row_id"
    return ParsedUpload(df, cols)
