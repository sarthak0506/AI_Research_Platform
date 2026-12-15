"""Report downloads (plan T8.7). Markdown is served from the database. PDF and DOCX are rendered
on the first request, written to the exports volume and recorded in ``report_exports``; later
requests read the file and check its SHA-256, re-rendering if the file is missing or changed."""

import asyncio
import hashlib
import os
import shutil
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Report, ReportExport
from app.reports.exports import ExportFormat, render_docx, render_pdf

RENDERERS = {"pdf": render_pdf, "docx": render_docx}


class ExportService:
    def __init__(self, session: AsyncSession, export_dir: str | Path) -> None:
        self.session = session
        self.export_dir = Path(export_dir)

    async def get(self, report: Report, fmt: ExportFormat) -> bytes:
        if fmt == "md":
            return report.markdown.encode()
        row = await self.session.scalar(
            select(ReportExport).where(
                ReportExport.report_id == report.id, ReportExport.format == fmt
            )
        )
        if row is not None:
            data = await asyncio.to_thread(_read, Path(row.path))
            if data is not None and hashlib.sha256(data).hexdigest() == row.sha256:
                return data
        # CPU-bound (WeasyPrint takes seconds): off the event loop
        data = await asyncio.to_thread(RENDERERS[fmt], report.markdown, report.title)
        digest = hashlib.sha256(data).hexdigest()
        path = self.export_dir / str(report.id) / f"{digest[:16]}.{fmt}"
        await asyncio.to_thread(_write, path, data)
        values = {"sha256": digest, "size_bytes": len(data), "path": str(path)}
        await self.session.execute(
            insert(ReportExport)
            .values(report_id=report.id, user_id=report.user_id, format=fmt, **values)
            .on_conflict_do_update(constraint="uq_report_exports_report_format", set_=values)
        )
        await self.session.commit()
        return data

    def remove_files(self, report_id: uuid.UUID) -> None:
        shutil.rmtree(self.export_dir / str(report_id), ignore_errors=True)


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)  # atomic: a reader never sees half a file
