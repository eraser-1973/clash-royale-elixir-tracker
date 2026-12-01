"""Pure observer terminal-state logic; tests use fake values, never processes."""
from ..models import integer, digest, text

TERMINAL_STATUSES = ("NORMAL_TARGET_EXIT", "OBSERVER_ERROR", "OBSERVER_INCOMPLETE",
                     "RUNTIME_LIMIT_REACHED", "OUTPUT_LIMIT_REACHED", "IDENTITY_MISMATCH")


def classify_error(error):
    # A missing PID before binding is incomplete, never evidence of normal exit.
    return "OBSERVER_INCOMPLETE" if isinstance(error, ProcessLookupError) else "OBSERVER_ERROR"


def validate_identity(value):
    if type(value) is not dict or set(value) != {"pid", "creation_filetime_100ns", "approval_sha256", "run_id"}:
        raise ValueError("PID/creation/approval/run binding required")
    integer(value["pid"], "pid", 1)
    integer(value["creation_filetime_100ns"], "creation time", 1)
    digest(value["approval_sha256"])
    text(value["run_id"], "run ID")
    return value


class ObserverSession:
    def __init__(self, target_identity, started_at):
        self.identity = dict(validate_identity(target_identity))
        self.started_at = text(started_at, "start timestamp")
        self.count = 0
        self.first = self.last = self.sample = None

    def add_sample(self, sample):
        timestamp = text(sample["observed_at_utc"], "sample timestamp")
        self.count += 1
        if self.first is None:
            self.first = timestamp
        self.last, self.sample = timestamp, dict(sample)

    def finish(self, event, ended_at, *, driver=None, reason=None):
        if event == "TARGET_EXIT":
            consistent = (self.count > 0 and type(driver) is dict and driver.get("status") == "DRIVER_COMPLETE"
                          and driver.get("target_identity") == self.identity)
            status = "NORMAL_TARGET_EXIT" if consistent else "OBSERVER_INCOMPLETE"
            if not consistent:
                reason = "Target exited without matching driver completion evidence"
        elif event in TERMINAL_STATUSES and event != "NORMAL_TARGET_EXIT":
            status = event
        else:
            raise ValueError("normal completion requires actual target-exit evidence")
        return dict(status=status, target_identity=self.identity, observer_started_at=self.started_at,
                    observer_ended_at=text(ended_at, "end timestamp"), sample_count=self.count,
                    first_sample_timestamp=self.first, last_sample_timestamp=self.last,
                    last_successful_sample=self.sample, error_reason=reason)
