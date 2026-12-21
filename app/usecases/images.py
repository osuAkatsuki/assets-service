import asyncio
import logging
from enum import Enum

from app.adapters import s3
from app.api.authorization import AbstractAuthorization
from app.errors import Error
from app.errors import ErrorCode


class ImageType(str, Enum):
    USER_AVATAR = "user_avatar"
    USER_PROFILE_BACKGROUND = "user_profile_background"

    def get_s3_folder(self) -> str:
        return {
            ImageType.USER_AVATAR: "avatars",
            ImageType.USER_PROFILE_BACKGROUND: "profile-backgrounds",
        }[self]


async def delete_image(
    image_type: ImageType,
    no_ext_file_name: str,
    authorization: AbstractAuthorization,
) -> None | Error:
    deletions = await asyncio.gather(
        *(
            s3.delete(
                file_name=f"{no_ext_file_name}.{ext}",
                directory=image_type.get_s3_folder(),
            )
            for ext in ["png", "jpg", "jpeg", "gif", "webp"]
        ),
    )
    if not all(deletions):
        return Error("Service Unavailable", ErrorCode.SERVICE_UNAVAILABLE)

    logging.info(
        "Deleted image",
        extra={
            "file_name": no_ext_file_name,
            "image_type": image_type,
            "authorization": authorization.format_for_logs(),
        },
    )
