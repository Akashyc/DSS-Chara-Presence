"""Import only the pinned MOSS sources without adding a model folder to sys.path."""
import hashlib
import sys
from types import ModuleType


def _load_modules(root, hashes, files):
    modules = {}
    for relative in files:
        path = root / relative
        source = path.read_bytes()
        if hashlib.sha256(source).hexdigest() != hashes[relative]:
            raise ValueError("MOSS source checksum mismatch")
        module = ModuleType("moss_local." + path.stem)
        module.__file__ = str(path)
        module.__package__ = "moss_local"
        sys.modules[module.__name__] = module
        exec(compile(source, str(path), "exec"), module.__dict__)
        modules[path.stem] = module
    return modules
