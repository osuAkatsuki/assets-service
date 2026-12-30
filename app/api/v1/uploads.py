from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter
from fastapi import Depends
from fastapi import Form
from fastapi import Response
from fastapi import UploadFile
from fastapi.responses import JSONResponse
from pydantic import IPvAnyAddress

import app.usecases.uploads
from app import pictures
from app.api.authorization import authorize_admin
from app.repositories.uploads import UploadType
from app.usecases.uploads import Uploader

router = APIRouter()


@router.post("/api/v1/uploads", dependencies=[Depends(authorize_admin)])
async def upload_picture(
    type: Annotated[UploadType, Form()],
    uploaded_by_user_id: Annotated[int, Form()],
    ip_address: Annotated[IPvAnyAddress, Form()],
    user_agent: Annotated[str, Form()],
    file: UploadFile,
) -> Response:
    """The caller has to check that the player may upload it, and to show it from then on."""
    try:
        upload_id = await app.usecases.uploads.store(
            type,
            await file.read(pictures.MAX_BYTES + 1),
            Uploader(uploaded_by_user_id, str(ip_address), user_agent),
        )
    except pictures.RefusedPicture as exc:
        return JSONResponse({"code": exc.refusal.value}, status_code=422)
    except app.usecases.uploads.NotStored:
        return JSONResponse({"code": "service_unavailable"}, status_code=503)
    return JSONResponse({"id": upload_id}, status_code=201)
