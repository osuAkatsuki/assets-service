from __future__ import annotations

from fastapi import Response

from app.adapters import s3

# Despite its name, browsers keep the picture. They only ask each time whether it's still the same, so a new one shows up
# right away.
KEEP_BUT_ASK = "no-cache"


async def picture_response(
    *,
    directory: str,
    file_name: str,
    default_file_name: str | None = None,
    known_etag: str | None,
) -> Response:
    """Answers with a picture, or without a body if the client's version (its `If-None-Match`) is still the same."""
    for name in (file_name, default_file_name):
        if name is None:
            continue
        download = await s3.download(name, directory, known_etag)
        if isinstance(download, s3.Download):
            return Response(
                content=download.body,
                media_type=download.content_type,
                headers={"Cache-Control": KEEP_BUT_ASK, "ETag": download.etag},
            )
        if download is s3.NoDownload.NOT_MODIFIED and known_etag is not None:
            return Response(
                status_code=304,
                headers={"Cache-Control": KEEP_BUT_ASK, "ETag": known_etag},
            )
        if download is s3.NoDownload.FAILED:
            # Not the default picture, which would stay after the failure is over.
            return Response(status_code=503, headers={"Cache-Control": "no-store"})
    return Response(status_code=404)
