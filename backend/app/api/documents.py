"""文档上传接口：解析 → 切片 → 向量化 → 入库。"""

import shutil
import tempfile
from pathlib import Path

from fastapi import APIRouter, HTTPException, UploadFile

from app.api.auth import CurrentUser

router = APIRouter()

_ALLOWED_SUFFIXES = {".txt", ".pdf"}


@router.post("/documents")
def upload_document(file: UploadFile, user: CurrentUser) -> dict:
    if not user["can_upload"]:
        raise HTTPException(403, "无文档上传权限")
    filename = file.filename or "unnamed"
    suffix = Path(filename).suffix.lower()
    if suffix not in _ALLOWED_SUFFIXES:
        raise HTTPException(status_code=400, detail="仅支持 .txt / .pdf 文件")

    from app.rag import loader, retriever, splitter

    with tempfile.NamedTemporaryFile(suffix=suffix, delete_on_close=False) as tmp:
        shutil.copyfileobj(file.file, tmp)
        tmp.close()
        tmp_path = Path(tmp.name)
        documents = loader.load_document(tmp_path)
        chunks = splitter.split_documents(documents)
        # 统一 source 为原始文件名（临时文件名为随机名）
        for chunk in chunks:
            chunk.metadata["source"] = filename
        count = retriever.add_documents(chunks)

    return {"filename": filename, "chunks": count}
