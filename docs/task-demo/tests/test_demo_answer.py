"""Demo deterministic test for task-demo.

The grader runs ``check(context)`` in a subprocess and expects a dict
``{"code": int, "msg": str}``; ``code == 0`` means passed.

``context`` shape:
    {
        "task": {id, kinds, input, confirmation},
        "output": "<final answer text>",
        "transcript": [step dicts: kind, name, input, output, error, ...],
        "trial": {run_id, task_id, trial_id, trial_index},
    }
"""

from __future__ import annotations

import json


def check(context: dict) -> dict:
    output = (context.get("output") or "").strip()
    if not output:
        return {"code": 1, "msg": "output is empty"}

    try:
        data = json.loads(output)
    except json.JSONDecodeError as exc:
        return {"code": 1, "msg": f"output is not valid JSON: {exc}"}

    if data.get("code") not in (0, "0"):
        return {"code": 1, "msg": f"unexpected response code: {data.get('code')!r}"}

    products = (data.get("data") or {}).get("products") or []
    if not isinstance(products, list):
        return {"code": 1, "msg": "data.products must be a list"}
    pois = {str(item.get("poi")) for item in products if isinstance(item, dict)}
    missing = {"10001", "10002"} - pois
    if missing:
        return {"code": 1, "msg": f"missing product POIs: {sorted(missing)}"}

    for item in products:
        discount = item.get("discount") or {}
        if str(discount.get("price")) not in ("0.7", "0.70"):
            return {"code": 1, "msg": f"unexpected discount for POI {item.get('poi')}: {discount!r}"}

    steps = context.get("transcript") or []
    successful_tools = [
        step for step in steps if step.get("kind") == "TOOL" and not step.get("error")
    ]
    if not successful_tools:
        return {"code": 1, "msg": "no successful TOOL step recorded in transcript"}

    trial_id = (context.get("trial") or {}).get("trial_id")
    return {"code": 0, "msg": f"trial {trial_id}: 2 product activities created with 7 折"}
