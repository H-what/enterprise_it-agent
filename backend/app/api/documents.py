"""文档上传接口：解析 → 切片 → 向量化 → 入库。"""

import tempfile
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile

from app.rag import loader, retriever, splitter

router = APIRouter()

_ALLOWED_SUFFIXES = {".txt", ".pdf"}


@router.post("/documents")
async def upload_document(file: UploadFile = File(...)) -> dict:
    filename = file.filename or "unnamed"
    suffix = Path(filename).suffix.lower()
    if suffix not in _ALLOWED_SUFFIXES:
        raise HTTPException(status_code=400, detail="仅支持 .txt / .pdf 文件")

    content = await file.read()
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(content)
        tmp_path = Path(tmp.name)

    try:
        documents = loader.load_document(tmp_path)
        chunks = splitter.split_documents(documents)
        # 统一 source 为原始文件名（临时文件名为随机名）
        for chunk in chunks:
            chunk.metadata["source"] = filename
        count = retriever.add_documents(chunks)
    finally:
        tmp_path.unlink(missing_ok=True)

    return {"filename": filename, "chunks": count}
