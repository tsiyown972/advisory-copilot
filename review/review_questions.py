"""从咨询分流记录中取编号和分类结果。排除用户原话及原始回复。"""

import ast
import csv
from pathlib import Path


def load(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == len({r["题号"] for r in rows})
    out = []
    for r in rows:
        base, first, second = r["标准路线"], r["V1"], r["V2.1"]
        missing = extra = set()
        if base == "CLARIFY":
            need = set(ast.literal_eval(r["标注槽位"]))
            got = set(ast.literal_eval(r["新版槽位"]))
            missing, extra = need - got, got - need
        out.append([r["题号"], base, first, second, sorted(missing), sorted(extra)])
    return out
