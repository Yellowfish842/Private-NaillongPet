"""Materials library package.

The public search contract lives on ``MaterialsService``:

    service = MaterialsService("data/nailongpet.db")
    service.search_docs("极限")
    # [{"title": ..., "path": ..., "snippet": ...}]

For a quick script, the module-level ``search_docs(q)`` uses the default
``data/nailongpet.db``.  The Qt panel is imported lazily so the service can be
tested without a GUI.
"""
from .api import get_service, search_docs
from .service import MaterialsService

__all__ = ["MaterialsService", "get_service", "search_docs"]
