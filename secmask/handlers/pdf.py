"""PDF ハンドラ（PyMuPDF）。

要件8: 黒い図形を重ねるだけの処理は行わない。墨消し注釈を適用（apply_redactions）して
該当範囲の文字・画像画素を実際に削除し、ガベージコレクション付きでファイルを再生成する。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional

from ..core.masking import apply_to_text
from ..core.models import FileJob, Finding, Issue, Location, Segment, Status
from ..core.safety import LIMITS, UnsafeFileError, atomic_write, check_file_size, sniff
from . import ocr
from .base import Handler, HandlerContext

log = logging.getLogger(__name__)

try:
    import pymupdf  # PyMuPDF >= 1.24
except ImportError:  # pragma: no cover
    try:
        import fitz as pymupdf  # type: ignore
    except ImportError:
        pymupdf = None

META_KEYS = ("title", "author", "subject", "keywords", "creator", "producer")


@dataclass
class PdfRef:
    kind: str           # page / annot / widget / link / meta
    page: int = -1
    key: str = ""
    xref: int = 0
    ocr: bool = False


@dataclass
class PdfState:
    data: bytes
    ocr_pages: set = field(default_factory=set)
    tessdata: str = ""
    lang: str = ""


def _tessdata(cmd: str) -> str:
    try:
        p = pymupdf.get_tessdata()
        if p:
            return p
    except Exception:
        pass
    import os
    cand = os.path.join(os.path.dirname(cmd), "tessdata")
    return cand if os.path.isdir(cand) else ""


class PdfHandler(Handler):
    name = "pdf"
    extensions = (".pdf",)

    def extract(self, job: FileJob, ctx: HandlerContext) -> None:
        if pymupdf is None:
            raise UnsafeFileError("PDF処理ライブラリ（PyMuPDF）が導入されていません")
        check_file_size(job.path)
        if sniff(job.path) != "pdf":
            raise UnsafeFileError("PDFファイルとして認識できません")
        with open(job.path, "rb") as fh:
            data = fh.read()
        try:
            doc = pymupdf.open(stream=data, filetype="pdf")
        except Exception:
            raise UnsafeFileError("PDFを開けません。破損している可能性があります")
        disp = job.display_name
        try:
            if doc.needs_pass:
                raise UnsafeFileError("パスワード保護（暗号化）されたPDFです。保護を解除してから処理してください")
            if doc.page_count > LIMITS.max_pdf_pages:
                raise UnsafeFileError("ページ数が上限を超えています")
            st = PdfState(data=data)
            job.doc_state = st
            if doc.is_encrypted:
                job.issues.append(Issue(disp, "情報", "権限パスワード付きPDFです。出力時は暗号化を解除して再生成します"))
            cmd = ocr.find_tesseract(ctx.tesseract_cmd) if ctx.ocr_enabled else None
            if cmd:
                st.tessdata = _tessdata(cmd)
                st.lang = ocr.pick_lang(cmd, ctx.ocr_lang) or "eng"
            img_pages_unchecked = []
            for pno in range(doc.page_count):
                page = doc[pno]
                has_images = bool(page.get_images(full=False))
                text = None
                if has_images and cmd and st.tessdata:
                    try:
                        tp = page.get_textpage_ocr(language=st.lang, dpi=200, full=False, tessdata=st.tessdata)
                        text = page.get_text("text", textpage=tp)
                        st.ocr_pages.add(pno)
                    except Exception:
                        log.warning("PDFページのOCRに失敗しました")
                        img_pages_unchecked.append(pno + 1)
                elif has_images:
                    img_pages_unchecked.append(pno + 1)
                if text is None:
                    text = page.get_text("text")
                if text.strip():
                    job.segments.append(Segment(text=text, kind="ocr" if pno in st.ocr_pages else "text",
                                                location=Location(file=disp, page=pno + 1, element="本文"),
                                                handler_ref=PdfRef("page", pno, ocr=pno in st.ocr_pages)))
                for annot in page.annots() or []:
                    info = annot.info
                    for key, ctxs in (("content", []), ("title", ["author"]), ("subject", [])):
                        val = info.get(key) or ""
                        if val.strip():
                            job.segments.append(Segment(text=val, kind="annot", context=ctxs,
                                                        location=Location(file=disp, page=pno + 1, element=f"注釈（{annot.type[1]}）"),
                                                        handler_ref=PdfRef("annot", pno, key, annot.xref)))
                for w in page.widgets() or []:
                    val = w.field_value
                    if isinstance(val, str) and val.strip() and val not in ("Off", "Yes"):
                        job.segments.append(Segment(text=val, kind="widget", context=[w.field_name or ""],
                                                    location=Location(file=disp, page=pno + 1, element=f"フォーム入力値（{w.field_name}）"),
                                                    handler_ref=PdfRef("widget", pno, w.field_name or "", w.xref)))
                for i, ln in enumerate(page.get_links()):
                    uri = ln.get("uri")
                    if uri:
                        job.segments.append(Segment(text=uri, kind="link",
                                                    location=Location(file=disp, page=pno + 1, element="ハイパーリンク"),
                                                    handler_ref=PdfRef("link", pno, str(i))))
            if img_pages_unchecked:
                pages = ", ".join(map(str, img_pages_unchecked[:20]))
                job.issues.append(Issue(disp, "要確認",
                                        f"画像を含むページ（{pages}）は OCR {'無効' if not ctx.ocr_enabled else '未導入/失敗'} のため画像内文字を検査していません", "画像"))
            elif st.ocr_pages:
                job.issues.append(Issue(disp, "情報", f"画像を含む {len(st.ocr_pages)} ページをOCRで検査しました（QRコード・手書き文字等は検出できない場合があります）", "画像"))
            meta = doc.metadata or {}
            for key in META_KEYS:
                val = meta.get(key) or ""
                if val.strip():
                    job.segments.append(Segment(text=val, kind="meta", context=[key],
                                                location=Location(file=disp, element=f"メタデータ（{key}）"),
                                                handler_ref=PdfRef("meta", key=key)))
            if doc.get_xml_metadata():
                job.issues.append(Issue(disp, "情報", "XMPメタデータは出力時に削除します", "メタデータ"))
            n_emb = doc.embfile_count()
            if n_emb:
                job.issues.append(Issue(disp, "警告", f"添付ファイル {n_emb} 件は内容を検査できないため、出力時に削除します", "添付ファイル"))
            if b"/JavaScript" in data or b"/JS" in data:
                job.issues.append(Issue(disp, "情報", "JavaScriptを検知しました（実行せず、出力時に削除します）", "スクリプト"))
        finally:
            doc.close()

    # ------------------------------------------------------------------
    def write(self, job: FileJob, by_seg: dict[int, list[Finding]], out_path: str, ctx: HandlerContext) -> list[Issue]:
        st: PdfState = job.doc_state
        doc = pymupdf.open(stream=st.data, filetype="pdf")
        issues: list[Issue] = []
        try:
            page_findings: dict[int, list[Finding]] = {}
            other: list[tuple[Segment, list[Finding]]] = []
            for seg in job.segments:
                fs = by_seg.get(seg.id)
                if not fs:
                    continue
                if seg.handler_ref.kind == "page":
                    page_findings.setdefault(seg.handler_ref.page, []).extend(fs)
                else:
                    other.append((seg, fs))

            # ページ本文を墨消ししてから、注釈・フォーム入力値・リンク・メタデータを書き換える（プレビューと同じ順序）
            failed = 0
            for pno, fs in page_findings.items():
                failed += self._redact_page(doc[pno], pno, fs, st)
            if failed:
                issues.append(Issue(job.display_name, "要確認", f"{failed} 件の検出箇所をPDF上で特定できず墨消しできませんでした（改行をまたぐ文字列など）", "本文"))

            # リンクは番号で指定するため、後ろの番号から削除してずれを防ぐ
            other.sort(key=lambda x: -int(x[0].handler_ref.key) if x[0].handler_ref.kind == "link" else 1)
            for seg, fs in other:
                msg = self._apply_other(doc, seg, fs)
                if msg:
                    issues.append(Issue(job.display_name, "情報", msg, "ハイパーリンク"))

            # 添付ファイル・JavaScript・XMP・サムネイル等の除去
            for name in list(doc.embfile_names()):
                doc.embfile_del(name)
            doc.scrub(attached_files=True, clean_pages=True, embedded_files=True, hidden_text=False,
                      javascript=True, metadata=False, redactions=False, remove_links=False,
                      reset_fields=False, reset_responses=True, thumbnails=True, xml_metadata=True)
            data = doc.tobytes(garbage=4, deflate=True, clean=True,
                               encryption=getattr(pymupdf, "PDF_ENCRYPT_NONE", 1))
        finally:
            doc.close()
        atomic_write(out_path, data)
        return issues

    def _redact_page(self, page, pno: int, fs: list[Finding], st: PdfState, mark: bool = True) -> int:
        """1ページ分の墨消し（文字・画像画素・線画を実際に削除）と置換ラベルの描画。位置を特定できなかった件数を返す。"""
        tp = None
        if pno in st.ocr_pages:
            try:
                tp = page.get_textpage_ocr(language=st.lang, dpi=200, full=False, tessdata=st.tessdata)
            except Exception:
                tp = None
        labels: list[tuple] = []
        seen = set()
        failed = 0
        for f in fs:
            rects = []
            for piece in [p for p in f.text.splitlines() if p.strip()]:
                try:
                    rects += page.search_for(piece.strip(), textpage=tp) if tp else page.search_for(piece.strip())
                except Exception:
                    pass
            if not rects:
                failed += 1
                if mark:
                    f.status = Status.FAILED
                    f.note = "PDF上の位置を特定できず墨消しできませんでした"
                continue
            for i, r in enumerate(rects):
                key = (round(r.x0, 1), round(r.y0, 1), round(r.x1, 1), round(r.y1, 1))
                if key in seen:
                    continue
                seen.add(key)
                page.add_redact_annot(r, fill=(0.88, 0.88, 0.88))
                if i == 0 and f.replacement:
                    labels.append((r, f.replacement))
        if seen:
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
                                  graphics=getattr(pymupdf, "PDF_REDACT_LINE_ART_IF_TOUCHED", 2),
                                  text=getattr(pymupdf, "PDF_REDACT_TEXT_REMOVE", 0))
        for r, label in labels:
            _draw_label(page, r, label)
        return failed

    @staticmethod
    def _apply_other(doc, seg: Segment, fs: list[Finding]) -> str:
        """注釈・フォーム入力値・リンク・メタデータの書き換え。通知文があれば返す。"""
        ref: PdfRef = seg.handler_ref
        new = apply_to_text(seg.text, fs)
        if ref.kind == "annot":
            for a in doc[ref.page].annots() or []:
                if a.xref == ref.xref:
                    a.set_info(**{ref.key: new})
                    a.update()
        elif ref.kind == "widget":
            for w in doc[ref.page].widgets() or []:
                if w.xref == ref.xref:
                    w.field_value = new
                    w.update()
        elif ref.kind == "link":
            page = doc[ref.page]
            links = page.get_links()
            idx = int(ref.key)
            if idx < len(links):
                page.delete_link(links[idx])
                return f"{ref.page + 1}ページの機密情報を含むリンクを削除しました"
        elif ref.kind == "meta":
            meta = dict(doc.metadata or {})
            meta[ref.key] = new
            doc.set_metadata({k: v for k, v in meta.items() if k in META_KEYS or k in ("creationDate", "modDate", "trapped")})
        return ""

    def page_count(self, job: FileJob) -> int:
        doc = pymupdf.open(stream=job.doc_state.data, filetype="pdf")
        try:
            return doc.page_count
        finally:
            doc.close()

    def preview_page(self, job: FileJob, by_seg: dict[int, list[Finding]], pno: int, zoom: float = 1.3) -> tuple[bytes, bytes, int]:
        """プレビュー用に、指定ページの変更前・変更後（実際に墨消しを適用）の画像を返す。元データは変更しない。"""
        st: PdfState = job.doc_state
        fs = [f for seg in job.segments if seg.handler_ref is not None and getattr(seg.handler_ref, "kind", "") == "page"
              and seg.handler_ref.page == pno for f in by_seg.get(seg.id, [])]
        mat = pymupdf.Matrix(zoom, zoom)
        doc = pymupdf.open(stream=st.data, filetype="pdf")
        try:
            before = doc[pno].get_pixmap(matrix=mat).tobytes("png")
            failed = self._redact_page(doc[pno], pno, fs, st, mark=False) if fs else 0
            # 注釈・フォーム入力値の書き換え（保存時と同じ順序・同じ処理）
            for seg in job.segments:
                ref = seg.handler_ref
                if getattr(ref, "kind", "") in ("annot", "widget") and ref.page == pno and by_seg.get(seg.id):
                    self._apply_other(doc, seg, by_seg[seg.id])
            after = doc[pno].get_pixmap(matrix=mat).tobytes("png")
        finally:
            doc.close()
        return before, after, failed

    def open_check(self, path: str) -> Optional[str]:
        try:
            doc = pymupdf.open(path)
            try:
                if doc.needs_pass or doc.page_count == 0:
                    return "PDFを開けません"
                doc[0].get_text()
            finally:
                doc.close()
        except Exception as e:
            return f"PDFとして開けません（{type(e).__name__}）"
        return None


def _draw_label(page, rect, label: str) -> None:
    """墨消し後の領域に置換後文字列を描画する（元の文字は既に削除済み）。"""
    size = max(4.0, min(11.0, rect.height * 0.8))
    for _ in range(6):
        rc = page.insert_textbox(rect, label, fontname="japan", fontsize=size, color=(0.2, 0.2, 0.2))
        if rc >= 0:
            return
        size *= 0.75
        if size < 3.5:
            break
