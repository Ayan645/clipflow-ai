from __future__ import annotations

from fastapi import Request
from clipflow.container import AppContainer


def get_ctx(request: Request) -> AppContainer:
    return request.app.state.ctx
