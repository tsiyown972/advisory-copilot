"""咨询服务质量复盘。复核原始记录，导出 CSV 和离线页面。"""

import csv
import json
import sys
from pathlib import Path

from review_questions import load

root = Path(__file__).resolve().parent


def generate():
    q = (
        load(sys.argv[1])
        if len(sys.argv) > 1
        else json.loads((root / "cases.json").read_text(encoding="utf-8"))
    )
    assert [sum(t[j] == t[1] for t in q) for j in (2, 3)] == [30, 34]
    assert (
        sum(r[1] == "CLARIFY" and r[1] == r[3] and not r[4] and not r[5] for r in q)
        == 4
    )

    assert len({t[0] for t in q}) == len(q) == 40
    assert sum(t[1] == "CLARIFY" and t[3] == t[1] for t in q) == 8
    assert sum(t[1] != t[2] and t[3] == t[1] for t in q) == 7
    assert sum(t[1] == t[2] and t[3] != t[1] for t in q) == 3

    panels = []

    def panel(
        tab,
        title,
        copy,
        stats,
        headers,
        rows,
        method,
        note,
        filter_name="筛选",
        default="全部",
    ):
        panels.append(
            {
                "tab": tab,
                "title": title,
                "copy": copy,
                "stats": stats,
                "heads": headers.split("|"),
                "rows": rows,
                "method": method,
                "note": note,
                "label": filter_name,
                "default": default,
            }
        )

    trans = {
        "AUTO_REPLY": "直接答复",
        "CLARIFY": "追问",
        "COPILOT_DRAFT": "起草材料",
        "ESCALATE_HUMAN": "转人工",
        "REJECT_SAFE": "拒绝处理",
        "institution": "院校",
        "degree_type": "学位类别",
        "target_direction": "目标方向",
        "course_module": "课程模块",
        "applicable_scope": "适用范围",
        "change_type": "变更类型",
        "start_date": "开始日期",
    }

    def word(x):
        return trans.get(x, "运行失败")

    def cn(xs):
        return "、".join(trans.get(x, x) for x in xs) or "—"

    rows = [
        [
            word(b),
            k,
            word(b),
            word(c),
            word(e),
            "正确" if b == e else "需调整",
            cn(miss),
            cn(extra),
        ]
        for k, b, c, e, miss, extra in q
    ]
    panel(
        "咨询分流",
        "选对了追问，为什么还要单独检查内容？",
        "40 条模拟咨询中，新版分流正确 34 条。8 条应当追问的咨询都选对路径，其中仅 4 条完整问到必要信息且没有多问。",
        [
            ("正确分流", "30 → 34 条"),
            ("应追问且选对", "8 / 8"),
            ("追问完全符合", "4 / 8"),
        ],
        "题号|期望方式|原版|新版|新版分流|少问的内容|多问的内容",
        rows,
        "按同一道题对比两版处理方式，技术失败计错。仅对标准方式为追问的题检查少问和多问。",
        "第 44 题应确认变更类型和日期，新版只追问了日期。对这类题要分别核对选了哪种处理方式和问了哪些信息。",
        "期望方式",
        "追问",
    )

    files = ["questions"]
    assert [len(p["rows"]) for p in panels] == [40]
    for name, p in zip(files, panels, strict=True):
        with (root / (name + ".csv")).open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f, lineterminator="\n")
            writer.writerow(p["heads"])
            for row in p["rows"]:
                assert len(row) == len(p["heads"]) + 1
                writer.writerow(
                    [
                        v.replace(",", "")
                        if isinstance(v, str)
                        and v.replace(",", "").replace(".", "").lstrip("-").isdigit()
                        else v
                        for v in row[1:]
                    ]
                )
        print(p["tab"], len(p["rows"]))
    template = (root / "layout.html").read_text(encoding="utf-8")
    data = json.dumps(panels, ensure_ascii=False, separators=(",", ":")).replace(
        "<", r"\u003c"
    )
    (root / "index.html").write_text(
        template.replace("@@DATA@@", data), encoding="utf8", newline="\n"
    )


if __name__ == "__main__":
    generate()
