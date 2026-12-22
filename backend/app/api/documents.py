"""文档上传接口。"""

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, UploadFile
from fastapi.routing import APIRoute
from pypdf.errors import PyPdfError

from app.api.auth import CurrentUser
from app.rag.loader import DocumentTooLarge

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_CHUNKS = 500


class UploadRoute(APIRoute):
    """在解析 multipart 时累计请求体大小，包括没有 Content-Length 的上传。"""

    def get_route_handler(self):
        handle = super().get_route_handler()

        async def limited(request: Request):
            remaining = MAX_FILE_BYTES + 64 * 1024  # 留出 multipart 头部空间

            async def receive():
                nonlocal remaining
                message = await request.receive()
                remaining -= len(message.get("body", b""))
                if remaining < 0:
                    raise HTTPException(413, "上传请求过大")
                return message

            return await handle(Request(request.scope, receive))

        return limited


router = APIRouter(route_class=UploadRoute)


@router.post("/documents")
def upload_document(file: UploadFile, user: CurrentUser) -> dict:
    if not user["can_upload"]:
        raise HTTPException(403, "无文档上传权限")
    filename = file.filename or ""
    if (
        len(filename) > 255
        or not filename.isprintable()
        or any(c in filename for c in "/\\")
    ):
        raise HTTPException(400, "文件名无效")
    suffix = Path(filename).suffix.lower()
    if suffix not in {".txt", ".pdf"}:
        raise HTTPException(400, "仅支持 .txt / .pdf 文件")
    if file.size is None or file.size > MAX_FILE_BYTES:
        raise HTTPException(413, "文件不能超过 10 MiB")

    from app.rag import loader, retriever, splitter

    version = retriever.reserve_version()
    try:
        parsed = loader.load_stream(filename, file.file)
    except DocumentTooLarge as exc:
        raise HTTPException(413, str(exc)) from None
    except (PyPdfError, ValueError):
        raise HTTPException(
            422, "请上传有效的 UTF-8 文本或未加密的文本型 PDF"
        ) from None

    chunks = splitter.split_documents(parsed.documents)
    if not chunks:
        raise HTTPException(422, "未提取到有效文本，扫描件请先进行文字识别")
    if len(chunks) > MAX_CHUNKS:
        raise HTTPException(413, "文档切片过多，请拆分上传")
    try:
        count = retriever.add_documents(chunks, version=version)
    except retriever.VersionConflict:
        raise HTTPException(409, "同名文档已有新版，本次上传未生效") from None
    result = {"filename": filename, "chunks": count}
    if parsed.skipped_pages:
        result["skipped_pages"] = parsed.skipped_pages
    if parsed.image_pages:
        result["image_pages"] = parsed.image_pages
    return result
