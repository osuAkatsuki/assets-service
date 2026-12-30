from __future__ import annotations

from collections.abc import Awaitable
from typing import Annotated

from fastapi import Form
from fastapi import Path
from fastapi import Response
from fastapi.responses import JSONResponse
from pydantic import AfterValidator
from pydantic import IPvAnyAddress

from app import pictures
from app.repositories.locks import AlreadyLocked
from app.usecases.avatars import UserNotFound
from app.usecases.clans import ClanNotFound
from app.usecases.uploads import Busy
from app.usecases.uploads import NotStored

MAX_INT = 2**31 - 1


def _without_scope(ip_address: IPvAnyAddress) -> IPvAnyAddress:
    if getattr(ip_address, "scope_id", None) is not None:
        raise ValueError("addresses of a local network can't be used")
    return ip_address


PathId = Annotated[int, Path(gt=0, le=MAX_INT)]
UploaderId = Annotated[int, Form(gt=0, le=MAX_INT)]
IPAddress = Annotated[IPvAnyAddress, AfterValidator(_without_scope), Form()]
# Empty if the program doesn't tell it
UserAgent = Annotated[str, Form()]


async def upload_response(change: Awaitable[str]) -> Response:
    """Answers with the id of the upload that `change` makes, or with why there's none."""
    try:
        upload_id = await change
    except pictures.RefusedPicture as exc:
        return JSONResponse({"code": exc.refusal.value}, status_code=422)
    except (Busy, AlreadyLocked):
        return JSONResponse({"code": "busy"}, status_code=503)
    except NotStored:
        return JSONResponse({"code": "service_unavailable"}, status_code=503)
    except UserNotFound:
        return JSONResponse({"code": "user_not_found"}, status_code=404)
    except ClanNotFound:
        return JSONResponse({"code": "clan_not_found"}, status_code=404)
    return JSONResponse({"upload_id": upload_id})
