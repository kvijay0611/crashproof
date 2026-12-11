from __future__ import annotations


class LostLease(Exception):
    """This process no longer owns the job lease."""


class CrashInterrupt(Exception):
    """Abort a step before its checkpoint. Tests use this to imitate SIGKILL."""


class StepAlreadyDone(Exception):
    """The step was checkpointed by the time we tried to start it."""


class JobBusy(Exception):
    """The job still holds a live worker lease."""


class WorkerUnavailable(Exception):
    """The requested worker process is not running."""


class StepFailed(Exception):
    def __init__(self, message: str, *, transient: bool = True) -> None:
        super().__init__(message)
        self.transient = transient
