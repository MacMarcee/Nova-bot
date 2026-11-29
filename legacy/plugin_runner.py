"""Runs one plugin in its own process. stdin: {"args": {...}} or {"args": null}
(null = only check that it imports). Prints '@@RESULT <json string>' last."""
import contextlib
import importlib.util
import io
import json
import os
import sys
import traceback

sys.dont_write_bytecode = True  # no __pycache__ in plugins/
# plugins may reuse Nova's helpers: from tools import subnet, calculate, find_files, ...
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main():
    path = sys.argv[1]
    args = json.loads(sys.stdin.read() or "{}").get("args")
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            spec = importlib.util.spec_from_file_location("nova_plugin", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            result = "ok" if args is None else mod.run(**args)
        text = str(result)
        printed = out.getvalue().strip()
        if printed and args is not None:
            text = printed + "\n" + text
    except Exception:  # noqa: BLE001 - report the plugin's error to Nova
        text = "ERROR: " + traceback.format_exc(limit=3)[-1500:]
    print("@@RESULT " + json.dumps(text[:8000], ensure_ascii=False))


if __name__ == "__main__":
    main()
