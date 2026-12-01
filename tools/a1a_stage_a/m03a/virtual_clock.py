"""Pure integer source-PTS-preserving affine timeline; no wall-clock access."""
from ..models import integer

TIME_SEMANTICS = 'SOURCE_PTS_PRESERVING'
VIRTUAL_CLOCK_POLICY = 'source-pts-affine-v1'
FORMULA = 'anchor_monotonic_ns + (source_pts_ns - source_pts_origin_ns)'


class SourcePtsVirtualClock:
    def __init__(self, *, anchor_monotonic_ns, source_pts_origin_ns):
        integer(anchor_monotonic_ns, 'explicit virtual anchor')
        integer(source_pts_origin_ns, 'explicit source origin')
        self.anchor_monotonic_ns = anchor_monotonic_ns
        self.source_pts_origin_ns = source_pts_origin_ns
        self._last_source = self._current = None

    def set_frame(self, source_pts_ns):
        integer(source_pts_ns, 'source PTS')
        if self._last_source is None:
            if source_pts_ns != self.source_pts_origin_ns:
                raise ValueError('first source frame must equal approved origin')
        elif source_pts_ns <= self._last_source:
            raise ValueError('source PTS must strictly increase')
        value = self.anchor_monotonic_ns + source_pts_ns - self.source_pts_origin_ns
        if self._current is not None and value <= self._current:
            raise ValueError('virtual capture time must strictly increase')
        self._last_source, self._current = source_pts_ns, value
        return value

    def __call__(self):
        if self._current is None:
            raise ValueError('virtual clock has no first frame')
        return self._current


def timeline_metadata(anchor, origin, repetition, pts_report, mapping_reference):
    integer(anchor, 'virtual anchor'); integer(origin, 'source origin'); integer(repetition, 'repetition')
    return dict(time_semantics=TIME_SEMANTICS, virtual_clock_policy=VIRTUAL_CLOCK_POLICY,
        source_time_base=pts_report['source_time_base'], source_pts_origin_ns=origin,
        virtual_clock_anchor_monotonic_ns=anchor, mapping_formula=FORMULA, mapping_version=1,
        repetition_id=repetition, timestamp_mapping_reference=mapping_reference,
        per_frame_evidence_reference=pts_report['per_frame_mapping_evidence_reference'])
