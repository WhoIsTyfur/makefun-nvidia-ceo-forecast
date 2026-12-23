"""Candidate forecasters for the benchmark. Each takes a case dict and returns {"forecasts": [...]}.

Names: "entry" (main.py defaults) or "entry:key=val;key=val" (main.py with parameters overridden), or any function
defined here.
"""
import importlib.util
import os

HERE = os.path.dirname(os.path.abspath(__file__))


def _load_main():
    spec = importlib.util.spec_from_file_location("entry", os.path.join(HERE, "..", "main.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ENTRY = _load_main()


def get(name):
    if name.startswith("entry"):
        params = {}
        if ":" in name:
            for kv in name.split(":", 1)[1].split(";"):
                k, v = kv.split("=")
                params[k] = float(v)
        return lambda case: ENTRY.forecast_case(case, params)
    return globals()[name]
