from datetime import datetime

from punchclock.ingest import punch_key
from punchclock.model import Punch

_line = [1]


def P(emp, local, kind=None, tz="America/New_York", offset=None, source="badge"):
    _line[0] += 1
    t = datetime.fromisoformat(local)
    return Punch(punch_key(emp, tz, t, offset, kind, source + str(_line[0])), emp, tz, t, offset, kind, source,
                 _line[0])
