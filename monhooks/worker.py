"""Invoke one Python function in a disposable child."""

import importlib.util
import json
import sys
from pathlib import Path


def main():
    entry, name, request, reply = sys.argv[1:]
    source = Path(entry)
    sys.path.insert(0, str(source.parent))
    spec = importlib.util.spec_from_file_location("_monhooks_entry", source)
    if spec is None or spec.loader is None:
        raise ValueError("expected a Python source file")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    context = json.loads(Path(request).read_text(encoding="utf-8"))
    result = getattr(module, name)(context)
    Path(reply).write_text(json.dumps({} if result is None else result, allow_nan=False),
                           encoding="utf-8")


if __name__ == "__main__":
    main()
