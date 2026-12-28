"""A synthetic joint review with one approved task and one earlier archive."""

from pathlib import Path

from vdc.workbench.samples import example

from .test_intake import sheet
from .test_task_reviews import TaskCase


def prepare(root, config):
    t = TaskCase()
    t.root = root
    t.start(config)

    def add(n, sample):
        settings = {
            "business": f"biz0{n}",
            "compliance": "audit01",
            "scope": "joint",
            "rules": False,
            "kind": "service",
            "population": {"outbound": "internal"},
            "authorized": True,
        }
        task = t.board.submit(settings, sheet(example(sample, Path())[1]), user=f"apply0{n}")
        latest = t.run_task(t.wait(task))
        assert latest["plan"]["population"]["exercise"]
        return t.compliance(latest)

    try:
        one = add(1, "orders-a")
        t.resolve(t.open_case("audit01"), user="audit01", message="已核对演练批次的本次统计口径")
        t.approve(one, "audit01")
        # No new subjects, so the second task was approved after the previous
        # case resolution, whose frozen evidence cannot include this version.
        two = add(2, "orders-a")
        t.approve(two, "audit01")
        t.archive(two)
        add(1, "orders-b")
        assert t.board.detail(one["id"], "audit01")["impact"]["state"] == "review"
        assert t.board.detail(two["id"], "apply02")["impact"]["state"] == "material"
        return t.board
    except Exception:
        t.board.close()
        raise
