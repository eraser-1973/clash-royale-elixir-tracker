"""Alternative loss representations; intentionally no operational Ledger."""
from dataclasses import dataclass
from .models import integer, text


@dataclass(frozen=True, slots=True)
class Gap:
    stream: str
    reason: str
    ranges: tuple
    dropped_record_count: int
    metadata_ref: str

    def __post_init__(self):
        if self.stream not in ("SUMMARY", "DETAIL"):
            raise ValueError("unknown stream")
        text(self.reason, "reason")
        text(self.metadata_ref, "metadata reference")
        integer(self.dropped_record_count, "dropped count")
        previous = -1
        count = 0
        ranges = tuple(tuple(pair) for pair in self.ranges)
        for start, end in ranges:
            integer(start, "range start")
            integer(end, "range end")
            if end < start or start <= previous:
                raise ValueError("exact ranges need ordered non-overlapping bounds")
            count += end - start + 1
            previous = end
        if count != self.dropped_record_count:
            raise ValueError("authored exact count must match ranges")
        object.__setattr__(self, "ranges", ranges)


def representation(gaps, mode, *, evidence_kind="MODEL_ONLY"):
    if evidence_kind != "MODEL_ONLY" or mode not in ("EXACT", "COVERING"):
        raise ValueError("explicit MODEL_ONLY and representation required")
    result = []
    for gap in gaps:
        if type(gap) is not Gap:
            raise TypeError("explicit Gap required")
        ranges = [list(v) for v in gap.ranges]
        if mode == "COVERING" and ranges:
            ranges = [[ranges[0][0], ranges[-1][1]]]
        result.append(dict(stream=gap.stream, reason=gap.reason, ranges=ranges,
                           dropped_record_count=gap.dropped_record_count,
                           metadata_ref=gap.metadata_ref,
                           exact_ranges_unavailable=mode == "COVERING"))
    return dict(evidence_kind="MODEL_ONLY", representation=mode, gaps=result,
                counter_representation="PYTHON_INT_UNBOUNDED_MODEL_NOT_FIXED_BYTES",
                policies=dict(merge=None, overflow=None, eviction=None, capacity=None),
                limitations="not actual Ledger memory, loss handling, or recovery")
