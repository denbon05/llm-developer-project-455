"""Prints one turn's rows of llm_calls, tool_calls and audit_log in time order."""
from __future__ import annotations

import json
import sys
from typing import LiteralString

from core import db

QUERY_BY_TABLE: dict[str, LiteralString] = {
    "llm_calls": "select * from llm_calls where trace_id = %s",
    "tool_calls": "select * from tool_calls where trace_id = %s",
    "audit_log": "select * from audit_log where trace_id = %s",
}


def find_newest_trace_id() -> str | None:
    """Returns the trace id of the newest row in the three tables."""
    newest_row = db.fetchone(
        """
        select trace_id from (
            select trace_id, ts from llm_calls
            union all select trace_id, ts from tool_calls
            union all select trace_id, ts from audit_log
        ) as trace_rows
        where coalesce(trace_id, '') <> ''
        order by ts desc
        limit 1
        """
    )
    return newest_row["trace_id"] if newest_row else None


def describe_trace_row(table: str, row: dict) -> str:
    """Returns one printed line: the time, the table and the row's main fields."""
    if table == "llm_calls":
        fields = [row["agent"], row["provider"], row["model"],
                  f"in={row['input_tokens']} out={row['output_tokens']}", f"{row['latency_ms']} ms"]
    elif table == "tool_calls":
        fields = [row["tool"], str(row["outcome"]), json.dumps(row["args"], ensure_ascii=False),
                  f"{row['latency_ms']} ms"]
    else:
        fields = [row["who"], row["what"], row["outcome"]]
        # An action records the value it changed, e.g. a card's status.
        if row["before"] is not None or row["after"] is not None:
            fields.append(f"{json.dumps(row['before'], ensure_ascii=False)} → "
                          f"{json.dumps(row['after'], ensure_ascii=False)}")
        if row["detail"]:
            fields.append(row["detail"])
    time_of_day = row["ts"].astimezone().strftime("%H:%M:%S.%f")[:-3]
    return f"{time_of_day} {table:<10} " + "  ".join(str(field) for field in fields)


def main() -> int:
    trace_id = sys.argv[1] if len(sys.argv) > 1 else find_newest_trace_id()
    if trace_id is None:
        print("no turns recorded yet")
        return 1
    rows_by_table = {table: db.fetchall(query, (trace_id,)) for table, query in QUERY_BY_TABLE.items()}
    print(f"trace {trace_id}: " + ", ".join(f"{len(rows)} in {table}" for table, rows in rows_by_table.items()))
    timeline = sorted(
        ((table, row) for table, rows in rows_by_table.items() for row in rows),
        key=lambda table_and_row: table_and_row[1]["ts"],
    )
    for table, row in timeline:
        print(describe_trace_row(table, row))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
