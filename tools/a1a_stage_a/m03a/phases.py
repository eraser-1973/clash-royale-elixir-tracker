"""Pure bookkeeping of explicitly supplied allocations; never samples memory."""
from ..models import integer

PHASES = ("PRE_WARMUP", "WARMUP_COMPLETED", "STABLE_SAMPLING", "REPETITION_RELEASED",
          "WHOLE_RUN", "POST_RELEASE_RETAINED")


class PhaseState:
    """Ordered live prefixes are allowed; terminal completeness is separate."""
    def __init__(self, repetition_count):
        integer(repetition_count, 'repetition count', 1)
        self.repetition_count = repetition_count
        self.phase = 'START'
        self.repetition = 0
        self.event_count = 0
        self.last_time = -1
        self.stable_counts = [0] * repetition_count

    def add(self, event):
        phase, rep = event['phase'], event['repetition_id']
        for k in ('event_sequence', 'repetition_id', 'monotonic_timestamp_ns'):
            integer(event[k], k)
        if event['event_sequence'] != self.event_count or event['monotonic_timestamp_ns'] <= self.last_time:
            raise ValueError('phase sequence/time must strictly increase')
        next_states = {
            'START': {'PRE_WARMUP'}, 'PRE_WARMUP': {'WARMUP_COMPLETED'},
            'WARMUP_COMPLETED': {'STABLE_SAMPLING', 'REPETITION_RELEASED'},
            'STABLE_SAMPLING': {'STABLE_SAMPLING', 'REPETITION_RELEASED'},
            'REPETITION_RELEASED': {'POST_RELEASE_RETAINED'}, 'WHOLE_RUN': set()}
        if self.phase == 'POST_RELEASE_RETAINED':
            legal = phase == ('WHOLE_RUN' if self.repetition == self.repetition_count - 1 else 'PRE_WARMUP')
            expected_rep = self.repetition if phase == 'WHOLE_RUN' else self.repetition + 1
        else:
            legal = phase in next_states[self.phase]
            expected_rep = self.repetition
        if not legal or rep != expected_rep or rep >= self.repetition_count:
            raise ValueError('illegal phase transition/repetition order')
        if phase == 'STABLE_SAMPLING': self.stable_counts[rep] += 1
        self.phase, self.repetition = phase, rep
        self.last_time = event['monotonic_timestamp_ns']
        self.event_count += 1

    def completeness_reasons(self):
        result = [] if self.phase == 'WHOLE_RUN' else ['PHASE_TIMELINE_INCOMPLETE']
        result.extend('PHASE_NO_STABLE_SAMPLING:' + str(i) for i,n in enumerate(self.stable_counts) if n == 0)
        return result


class PeakBook:
    def __init__(self):
        self.repetition = None
        self.repetition_peak = 0
        self.whole_peak = 0

    def before_reset(self, phase, repetition, current, peak):
        """Preserve old counters without attributing an old peak to a new phase."""
        if phase not in ('PRE_WARMUP', 'WARMUP_COMPLETED', 'POST_RELEASE_RETAINED'):
            raise ValueError('unapproved reset boundary')
        for k,v in (('repetition',repetition),('current',current),('peak',peak)):
            integer(v,k)
        if current > peak: raise ValueError('current exceeds peak')
        self.whole_peak = max(self.whole_peak,peak)
        return dict(phase=phase,repetition_id=repetition,current_before_reset=current,
                    peak_before_reset=peak,reset_action='RESET_AFTER_PRESERVATION')

    def boundary(self, phase, repetition, current, peak):
        if phase not in PHASES:
            raise ValueError("unknown memory phase")
        for name, value in (("repetition", repetition), ("current", current), ("peak", peak)):
            integer(value, name)
        if current > peak:
            raise ValueError("traced current cannot exceed reported peak")
        if repetition != self.repetition:
            if phase != "PRE_WARMUP" or (self.repetition is not None and repetition <= self.repetition):
                raise ValueError("new repetitions require ordered PRE_WARMUP boundary")
            self.repetition, self.repetition_peak = repetition, 0
        self.repetition_peak = max(self.repetition_peak, peak)
        self.whole_peak = max(self.whole_peak, peak)
        return dict(phase=phase, repetition=repetition, python_current_bytes=current,
                    python_phase_peak_bytes=peak, python_repetition_peak_bytes=self.repetition_peak,
                    python_whole_run_peak_bytes=self.whole_peak,
                    before_reset=phase == "WARMUP_COMPLETED",
                    sampled_current_is_instantaneous_peak=False)
