"""AC-5 / BR-4: two managers approving at the same moment cannot overspend a fund.

Each thread uses its own SQLite connection (as separate server processes would). The funds read is
slowed down to widen the read->write window, so without the BEGIN IMMEDIATE lock both approvals
would see $500 available and both would succeed.
"""

import threading
import time

import pytest
from helpers import as_staff, new_request

from community_bridge import repository
from community_bridge.db import connect
from community_bridge.errors import AppError
from community_bridge.services import approve_request, get_funding_summary


@pytest.mark.parametrize("run", range(20))
def test_competing_approvals_cannot_overspend(db_file, monkeypatch, run):
    setup = connect(db_file)
    r1 = new_request(setup, amount="300.00", fund_id="fund_cb_small")
    r2 = new_request(setup, amount="300.00", fund_id="fund_cb_small")

    real = repository.fund_balances

    def slow(*args, **kwargs):
        rows = real(*args, **kwargs)
        time.sleep(0.05)
        return rows

    monkeypatch.setattr(repository, "fund_balances", slow)
    barrier = threading.Barrier(2)
    results: dict[str, str] = {}

    def worker(staff: str, rid: str) -> None:
        c = connect(db_file)
        try:
            barrier.wait()
            approve_request(c, as_staff(c, staff), request_id=rid)
            results[rid] = "ok"
        except AppError as e:
            results[rid] = str(e.code)
        except Exception as e:  # noqa: BLE001 - surface unexpected failures in the assertion
            results[rid] = f"unexpected: {e!r}"
        finally:
            c.close()

    threads = [threading.Thread(target=worker, args=a) for a in (("cb_manager", r1), ("cb_manager_2", r2))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sorted(results.values()) == ["INSUFFICIENT_FUNDS", "ok"]
    s = get_funding_summary(setup, as_staff(setup, "cb_finance"), fund_id="fund_cb_small").funds[0]
    assert (s.committed.display, s.available.display) == ("300.00", "200.00")
    setup.close()
