"""Bounded reads for multipart uploads after Starlette has parsed the form."""

from __future__ import annotations

from fastapi import UploadFile


class UploadTooLarge(ValueError):
    pass


async def read_upload_limited(file: UploadFile, max_bytes: int) -> bytes:
    data = await file.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise UploadTooLarge
    return data

