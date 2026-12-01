"""Canonical evidence tables, distinct from the JSONL payload being sized."""
import csv
import io
import json
from pathlib import Path


SIZE_COLUMNS = ("record_sequence", "record_type", "evidence_kind", "input_kind",
                "payload_bytes", "framing_bytes", "serialized_bytes", "serializer_version",
                "run_id", "schema_version", "source_sequence", "source_pts_ns", "missing_reasons_json")
MEMORY_COLUMNS = (
    "record_sequence", "measurement_id", "record_type", "evidence_kind", "input_kind",
    "recognition_mode", "run_id", "approval_sha256", "sample_source", "phase", "repetition",
    "source_frame_index", "source_pts_text", "source_pts_ns", "observed_monotonic_ns",
    "observed_at_utc", "observer_timestamp_ticks", "observer_timestamp_frequency",
    "target_pid", "target_creation_filetime_100ns", "python_current_bytes",
    "python_phase_peak_bytes", "python_repetition_peak_bytes", "python_whole_run_peak_bytes",
    "process_working_set_bytes", "process_private_memory_bytes", "process_peak_working_set_bytes",
    "source_references_json", "coverage_json", "missing_reasons_json",
    "measurement_stage", "implementation_revision", "accounting_method", "accounting_method_version",
    "sample_id", "sample_sequence", "sample_time", "dedup_scope", "shared_allocation_policy",
    "ownership_scope", "native_coverage", "excluded_allocations", "serialization_copy_policy",
    "allocator_status", "gc_status", "observer_status", "uncertainty", "metadata_references_json",
    "observer_timestamp_clock", "observer_monotonic_timestamp", "observer_monotonic_ns",
    "driver_monotonic_ns", "phase_event_sequence", "phase_event_monotonic_ns", "repetition_id",
    "pipeline_capture_virtual_ns")

PYTHON_METRICS = frozenset(('python_current_bytes','python_phase_peak_bytes','python_repetition_peak_bytes','python_whole_run_peak_bytes'))
PROCESS_METRICS = frozenset(('process_working_set_bytes','process_private_memory_bytes','process_peak_working_set_bytes'))
OBSERVER_CLOCK = frozenset(('observer_timestamp_ticks','observer_timestamp_frequency','observer_timestamp_clock',
                          'observer_monotonic_timestamp','observer_monotonic_ns'))
FRAME_CONTEXT = frozenset(('source_frame_index','source_pts_text','source_pts_ns','pipeline_capture_virtual_ns'))
MISSING_REASON_CODES = frozenset(('NOT_APPLICABLE_TO_DRIVER_PYTHON','NOT_APPLICABLE_TO_EXTERNAL_PROCESS',
                                'NO_FRAME_CONTEXT','OPTIONAL_DIAGNOSTIC_NOT_RECORDED'))


def missing_contract(row):
    """Exact source-specific applicability, independent of caller reason claims."""
    source = row.get('sample_source')
    if source not in ('DRIVER_PYTHON','EXTERNAL_PROCESS'):
        raise ValueError('explicit valid sample_source required')
    na = PROCESS_METRICS | OBSERVER_CLOCK if source == 'DRIVER_PYTHON' else PYTHON_METRICS | {'driver_monotonic_ns'} | FRAME_CONTEXT
    code = 'NOT_APPLICABLE_TO_' + source
    permitted = {k:code for k in na}
    if source == 'DRIVER_PYTHON' and row.get('source_frame_index') in (None,''):
        permitted.update({k:'NO_FRAME_CONTEXT' for k in FRAME_CONTEXT})
    permitted['coverage_json'] = 'OPTIONAL_DIAGNOSTIC_NOT_RECORDED'
    return na,permitted


def validate_missing_reasons(row):
    na, permitted = missing_contract(row)
    reasons = json.loads(row.get('missing_reasons_json') or '{}')
    if type(reasons) is not dict or set(reasons) - (set(MEMORY_COLUMNS)-{'missing_reasons_json'}):
        raise ValueError('invalid missing reason fields')
    for k in MEMORY_COLUMNS:
        if k == 'missing_reasons_json': continue
        empty = row.get(k) in (None,'')
        if k in na and not empty:
            raise ValueError('non-applicable source field carries data: ' + k)
        if empty:
            if k not in permitted or reasons.get(k) != permitted[k]:
                raise ValueError('required field missing or incorrect missing reason: ' + k)
        elif k in reasons:
            raise ValueError('missing reason on non-null field: ' + k)
    if any(v not in MISSING_REASON_CODES for v in reasons.values()):
        raise ValueError('unknown missing reason code')
    return row


def json_text(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def csv_line(values):
    converted = []
    for value in values:
        if value is None:
            converted.append("")
        elif type(value) is bool:
            converted.append("true" if value else "false")
        elif type(value) in (str, int):
            converted.append(str(value))
        else:
            raise TypeError("CSV cells require explicit text, integer, bool or missing value")
    buffer = io.StringIO(newline="")
    csv.writer(buffer, quoting=csv.QUOTE_ALL, lineterminator="\n").writerow(converted)
    return buffer.getvalue().encode("utf-8")


class CSVStream:
    """Exclusive deterministic writer; budget is shared with external sidecars."""
    def __init__(self, path, columns, budget=None):
        self.path, self.columns, self.budget = Path(path), tuple(columns), budget
        self.file = self.path.open("xb")
        self.bytes_written = 0
        try:
            self._write(csv_line(self.columns))
        except BaseException:
            self.file.close()
            raise

    def _write(self, encoded):
        if self.budget is not None:
            self.budget.consume(len(encoded))
        self.file.write(encoded)
        self.file.flush()
        self.bytes_written += len(encoded)

    def write(self, row):
        if set(row) - set(self.columns):
            raise ValueError("unknown CSV column")
        self._write(csv_line([row.get(k) for k in self.columns]))

    def close(self):
        self.file.close()
        if self.path.stat().st_size != self.bytes_written:
            raise OSError("independent CSV file-size parity failure")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def write_csv(path, columns, rows, budget=None):
    with CSVStream(path, columns, budget) as stream:
        for row in rows:
            stream.write(row)
    return Path(path).stat().st_size


def memory_row(values):
    if set(values) - set(MEMORY_COLUMNS):
        raise ValueError("unknown memory sample field")
    result = {k: values.get(k) for k in MEMORY_COLUMNS}
    reasons = json.loads(values.get("missing_reasons_json") or "{}")
    _, permitted = missing_contract(result)
    for key, value in result.items():
        if value in (None,'') and key != 'missing_reasons_json' and key in permitted:
            reasons.setdefault(key,permitted[key])
    result["missing_reasons_json"] = json_text(reasons)
    return validate_missing_reasons(result)


def read_memory_rows(path):
    with Path(path).open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != list(MEMORY_COLUMNS):
            raise ValueError("memory CSV schema mismatch")
        for row in reader:
            if None in row or any(v is None for v in row.values()):
                raise ValueError("malformed memory row")
            yield row
