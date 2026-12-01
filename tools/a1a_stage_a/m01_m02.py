"""Synthetic structural counts/sizes only; no Vision/history/GT import."""
from .models import integer, text
from .serializer import payload, plain, SERIALIZER_VERSION
from .csv_evidence import SIZE_COLUMNS, write_csv, json_text

FIRST = ("occupied_filtered", "prequalification_rejected", "qualified_components",
         "explicit_unclassified_prequalification")
SECOND = ("prior_presence_filtered", "released_region_suppressed", "capacity_rejected",
          "admitted_new", "other_qualified_rejected", "explicit_unclassified_qualified")
BUCKETS = ("raw_components", *FIRST, *SECOND)


def check_components(values):
    if type(values) is not dict:
        raise ValueError("component record must be a mapping; only explicit None denotes missing frame metadata")
    if set(values) - set(BUCKETS):
        raise ValueError("unknown component bucket")
    counts = {k: values.get(k) for k in BUCKETS}
    for k, v in counts.items():
        if v is not None:
            integer(v, k)
    equations = []
    for total, parts in (("raw_components", FIRST), ("qualified_components", SECOND)):
        terms = [counts[k] for k in (total, *parts)]
        equations.append(None if any(v is None for v in terms) else terms[0] == sum(terms[1:]))
    status = "INCOMPLETE" if any(v is None for v in counts.values()) else (
        "COMPLETE" if all(equations) else "INCONSISTENT")
    return dict(status=status, counts=counts, equations=equations,
                evidence_kind="SYNTHETIC_STRUCTURAL_TEST",
                scope="authored structure, NOT actual Vision branch counts")


def count_items(items):
    entities = dict.fromkeys(("component", "proposal", "track", "notification"), 0)
    streams = dict(SUMMARY=0, DETAIL=0)
    for entity, stream in items:
        if entity not in entities or stream not in streams:
            raise ValueError("unknown structural entity or stream")
        entities[entity] += 1
        streams[stream] += 1
    return dict(entity_counts=entities, stream_counts=streams,
                evidence_kind="SYNTHETIC_STRUCTURAL_TEST")


def structural_inputs(items):
    """Explicit authored structures, with no Vision/GT/history interpretation."""
    for sequence, (entity, stream) in enumerate(items):
        if entity not in ("component", "proposal", "track", "notification") or stream not in ("SUMMARY", "DETAIL"):
            raise ValueError("unknown authored structural category")
        yield dict(entity_kind=entity, record_type=stream, record_sequence=sequence,
                   evidence_kind="SYNTHETIC_STRUCTURAL_TEST")


def analyze_sizes(records, path, *, run_id=None, schema_version=None):
    """Sequence uniqueness scope: the entire finite M02 input/export, across types.

    Input order is retained, not sorted; uniqueness does not imply increasing order.
    """
    rows = []
    seen = set()
    for record in records:
        value = plain(record)
        row_run_id = value.get('run_id',run_id)
        row_schema_version = value.get('schema_version',schema_version)
        if row_run_id is None or row_schema_version is None:
            raise ValueError('explicit run_id and schema_version required')
        text(row_run_id,'run ID')
        integer(row_schema_version,'schema version',1)
        if row_schema_version != 1: raise ValueError('unsupported structural schema version')
        source = {k:value.get(k) for k in ('source_sequence','source_pts_ns')}
        for k,v in source.items():
            if v is not None: integer(v,k)
        for key in SIZE_COLUMNS[:4]:
            if key not in value:
                raise ValueError("explicit sequence/type/evidence/input classification required")
        integer(value["record_sequence"], "record sequence")
        if value["record_sequence"] in seen:
            raise ValueError("duplicate record_sequence within M02 export")
        seen.add(value["record_sequence"])
        if value["record_type"] not in ("SUMMARY", "DETAIL", "LEDGER_MODEL", "MEMORY_SAMPLE"):
            raise ValueError("unknown record_type enum")
        if value["evidence_kind"] not in ("SYNTHETIC_STRUCTURAL_TEST", "MODEL_ONLY"):
            raise ValueError("M02 structural sizing cannot claim actual baseline/buffer measurement")
        if value["input_kind"] not in ("SYNTHETIC", "STRUCTURED"):
            raise ValueError("structural input kind required")
        if value["record_type"] == "LEDGER_MODEL" and value["evidence_kind"] != "MODEL_ONLY":
            raise ValueError("M07 serialization must remain MODEL_ONLY")
        size = len(payload(record))
        rows.append(dict(**{k: value[k] for k in SIZE_COLUMNS[:4]}, payload_bytes=size, framing_bytes=1,
                         serialized_bytes=size + 1, serializer_version=SERIALIZER_VERSION,
                         run_id=row_run_id,schema_version=row_schema_version,**source,
                         missing_reasons_json=json_text({k:'NO_AUTHORED_SOURCE_REFERENCE' for k,v in source.items() if v is None})))
    file_bytes = write_csv(path, SIZE_COLUMNS, rows)
    kinds = sorted({r["evidence_kind"] for r in rows})
    totals = dict(payload_bytes=sum(r["payload_bytes"] for r in rows),
                  framing_bytes=sum(r["framing_bytes"] for r in rows),
                  serialized_bytes=sum(r["serialized_bytes"] for r in rows),
                  csv_evidence_file_bytes=file_bytes, file_bytes=file_bytes,
                  file_bytes_kind="CSV_EVIDENCE_TABLE_NOT_PAYLOAD_JSONL", evidence_kinds=kinds,
                  evidence_kind=kinds[0] if len(kinds) == 1 else "MIXED_SEE_ROWS")
    return tuple(rows), totals


COUNT_COLUMNS = ("record_sequence", "record_type", "measurement_id", "evidence_kind", "input_kind",
                 "frame_id", "entity_kind", "stream_kind", "count", "frame_status", "component_status",
                 "denominator_frame_count", "observed_frame_count", *BUCKETS, "missing_reasons_json",
                 "run_id", "schema_version", "source_sequence", "source_pts_ns")


def analyze_frames(frames, path, *, input_kind, run_id, schema_version):
    """Finite authored frames only: explicit empty != missing/unobserved."""
    if input_kind not in ("STRUCTURED", "SYNTHETIC"):
        raise ValueError("authored inputs only")
    text(run_id,'explicit run ID'); integer(schema_version,'schema version',1)
    if schema_version != 1: raise ValueError('unsupported structural schema version')
    # Materialize outer and nested iterators once, then validate before aggregating.
    frames = tuple(dict(f, items=None if f["items"] is None else tuple(f["items"])) for f in frames)
    if len({f["frame_id"] for f in frames}) != len(frames):
        raise ValueError("duplicate frame ID")
    for f in frames:
        if f["items"] is not None:
            count_items(f["items"])
        check_components({} if f["components"] is None else f["components"])
        for k in ('source_sequence','source_pts_ns'):
            if f.get(k) is not None: integer(f[k],k)
    observed = sum(f["items"] is not None for f in frames)
    cross = {k: dict(SUMMARY=0, DETAIL=0) for k in ("component", "proposal", "track", "notification")}
    rows = []
    for frame in frames:
        items = frame["items"]
        counts = count_items(items) if items is not None else None
        local = {k: dict(SUMMARY=0, DETAIL=0) for k in cross}
        if counts is not None:
            for entity, stream in items:
                local[entity][stream] += 1
                cross[entity][stream] += 1
        components = check_components({} if frame["components"] is None else frame["components"])
        status = components["status"] if items is not None else "INCOMPLETE"
        for entity in cross:
            for stream in ("SUMMARY", "DETAIL"):
                missing = {k: "UNOBSERVED_COMPONENT_BUCKET" for k, v in components["counts"].items() if v is None}
                if items is None:
                    missing["count"] = "FRAME_ITEMS_UNOBSERVED"
                source = {k:frame.get(k) for k in ('source_sequence','source_pts_ns')}
                missing.update({k:'NO_AUTHORED_SOURCE_REFERENCE' for k,v in source.items() if v is None})
                rows.append(dict(record_sequence=len(rows), record_type=stream, measurement_id="M01",
                    evidence_kind="SYNTHETIC_STRUCTURAL_TEST", input_kind=input_kind,
                    frame_id=frame["frame_id"], entity_kind=entity, stream_kind=stream,
                    count=local[entity][stream] if items is not None else None,
                    frame_status=status, component_status=components["status"],
                    denominator_frame_count=len(frames), observed_frame_count=observed,
                    **components["counts"], missing_reasons_json=json_text(missing),
                    run_id=run_id,schema_version=schema_version,**source))
    write_csv(path, COUNT_COLUMNS, rows)
    total = cross if observed == len(frames) else {k: dict(SUMMARY=None, DETAIL=None) for k in cross}
    return dict(denominator_frame_count=len(frames), observed_frame_count=observed,
                cross_tab=total, observed_cross_tab=cross, evidence_kind="SYNTHETIC_STRUCTURAL_TEST")
