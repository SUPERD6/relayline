"""What is wrong with a whole answer of the one interface, by its description (ccx/data/api.json). Only the tests ask: ccx
checks what it is asked, not what it says."""
from ccx.apispec import faults


def answer_faults(spec: dict, call: str, answer) -> list[str]:
    """What is wrong with a whole answer to a call, envelope and all."""
    bad = faults(spec, "envelope", answer, call, out=spec["calls"][call]["out"])
    if not bad and ("data" in answer, "error" in answer) != (answer["ok"], not answer["ok"]):
        bad.append(f"{call}: `data` goes with ok, `error` with not ok")
    if not bad:
        rule, yes = spec["calls"][call], ((answer.get("data") or {}).get("done") or {}).get("confirm")
        if not answer["ok"] and answer["error"]["code"] not in rule["errors"]:
            bad.append(f"{call}: {answer['error']['code']} is not among its errors")
        if yes and yes["kind"] not in rule["confirm"]:
            bad.append(f"{call}: no yes of the kind {yes['kind']} is written with it")
    return bad
