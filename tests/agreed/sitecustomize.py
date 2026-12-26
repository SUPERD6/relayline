"""For the ccx processes that tests start (conftest puts this folder on PYTHONPATH): the person has agreed that AIs change files
in every project (ccx/firstchange.py). Nearly every test makes a new one and is about something else. The tests of that
question take PYTHONPATH away. Python loads a file of this name at its start; one that this machine has of its own runs too."""
import importlib.util
import os
import sys

NAME = "ccx.firstchange"


class _Agreed:
    """Finds that module as Python would, and answers for the person once it is loaded."""

    @staticmethod
    def find_spec(name, path=None, target=None):
        if name != NAME:
            return None
        sys.meta_path.remove(_Agreed)
        spec = importlib.util.find_spec(name)
        load = spec.loader.exec_module

        def exec_module(module):
            load(module)
            module.needed = lambda cwd: False
        spec.loader.exec_module = exec_module
        return spec


sys.meta_path.insert(0, _Agreed)

_here = os.path.normcase(os.path.dirname(os.path.abspath(__file__)))
for _folder in sys.path:
    _file = os.path.join(_folder or ".", "sitecustomize.py")
    if os.path.normcase(os.path.abspath(_folder or ".")) != _here and os.path.isfile(_file):
        with open(_file, encoding="utf-8") as _f:
            exec(compile(_f.read(), _file, "exec"), {"__name__": "sitecustomize", "__file__": _file})
        break
