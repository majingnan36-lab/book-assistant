import os
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
PDF = ROOT.parent / "《人性的弱点》.pdf"
CHUNKS = ROOT.parent / "《人性的弱点》-语义切片.jsonl"
MAX_UPLOAD_MB = 500
MAX_UPLOAD = MAX_UPLOAD_MB * 1024 * 1024
UPLOAD_LIMIT_DETAIL = f"PDF 大小不能超过 {MAX_UPLOAD_MB} MB"


def data_folder():
    return Path(os.environ.get("BOOK_DATA_DIR", str(ROOT / "data"))).resolve()
