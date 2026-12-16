from typing import Annotated

from fastapi import Depends, Request

from .storage import Storage


def get_storage(request: Request) -> Storage:
    return request.app.state.storage


StorageDep = Annotated[Storage, Depends(get_storage)]
