"""Entry point: python -m shotsync ...  or  python <folder>/shotsync ..."""

if __package__ in (None, ""):
    # run as a folder (python path/shotsync): import the package from the folder that contains it
    import os
    import sys

    _here = os.path.dirname(os.path.abspath(__file__))
    sys.path[:] = [p for p in sys.path if os.path.abspath(p or ".") != _here]
    sys.path.insert(0, os.path.dirname(_here))
    from shotsync.main import main
else:
    from .main import main

if __name__ == "__main__":
    raise SystemExit(main())
