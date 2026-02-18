import os, sys, runpy
ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
runpy.run_module("core.task_runner", run_name="__main__")
