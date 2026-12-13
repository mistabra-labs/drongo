"""Optional dependencies of drongo.gis, imported on first use."""
from __future__ import annotations

import importlib

_PIP = {"pyproj": "pyproj", "rasterio": "rasterio", "pyarrow": "pyarrow", "shapely": "shapely", "cv2": "opencv-python"}


def need(module: str, extra: str = "gis"):
    """Import an optional dependency, or explain how to install it."""
    try:
        return importlib.import_module(module)
    except ImportError as e:                                    # pragma: no cover - depends on env
        raise ImportError(f"{module} is needed for this drongo.gis feature: "
                          f"pip install \"drongo-geo[{extra}]\" (or pip install {_PIP.get(module, module)})") from e
