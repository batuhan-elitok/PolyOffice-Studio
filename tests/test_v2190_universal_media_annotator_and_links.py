"""Universal Media & Office Attachments, Blue Links & Image Annotator Suite (v2.19.0-dev.1):
1. Pure-Python extraction & upload of real DOCX (Word), PPTX (PowerPoint), XLSX (Excel),
   PDF (with FlateDecode zlib stream), MP3, WAV, MP4, and ZIP archives.
2. HTTP `Range: bytes=0-15` -> `206 Partial Content` for video/audio seeking + `Content-Disposition: attachment`
   for documents/archives + strict blocking of `.exe` and spoofed images.
3. Credential masking inside extracted Office/PDF text (`[GİZLİ-ANAHTAR-MASKELENDİ]`).
4. Node.js tests for `extractUrls`, `formatUserTextWithLinks` (Antigravity blue pills + XSS safety),
   and `annotator.js` module loading + HTTP `/assets/annotator.js`.
"""
from __future__ import annotations

import base64
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import urllib.error
import urllib.request
import zipfile
import zlib

from polyoffice import __version__
from polyoffice.web_server import StudioServer

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_UI_DIR = REPO_ROOT / "polyoffice" / "web_ui"


def _make_docx_bytes(paragraphs: list[str]) -> bytes:
    buf = io.BytesIO()
    p_xml = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{p_xml}</w:body></w:document>"
    )
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", doc_xml)
    return buf.getvalue()


def _make_pptx_bytes(slides: list[str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for idx, text in enumerate(slides, 1):
            xml = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                f"<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>"
            )
            zf.writestr(f"ppt/slides/slide{idx}.xml", xml)
    return buf.getvalue()


def _make_xlsx_bytes(rows: list[list[str]]) -> bytes:
    buf = io.BytesIO()
    shared = []
    shared_idx = {}
    row_xmls = []
    for r_i, row in enumerate(rows, 1):
        cells = []
        for val in row:
            if val not in shared_idx:
                shared_idx[val] = len(shared)
                shared.append(val)
            cells.append(f'<c t="s"><v>{shared_idx[val]}</v></c>')
        row_xmls.append(f'<row r="{r_i}">{"".join(cells)}</row>')
    ss_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        + "".join(f"<si><t>{s}</t></si>" for s in shared)
        + "</sst>"
    )
    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<sheetData>{''.join(row_xmls)}</sheetData></worksheet>"
    )
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("xl/sharedStrings.xml", ss_xml)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return buf.getvalue()


def _make_pdf_bytes(text: str) -> bytes:
    stream = zlib.compress(f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("latin-1"))
    return (
        b"%PDF-1.4\n1 0 obj << /Type /Page >> endobj\n"
        b"2 0 obj << /Filter /FlateDecode /Length "
        + str(len(stream)).encode("ascii")
        + b" >>\nstream\n"
        + stream
        + b"\nendstream\nendobj\n%%EOF\n"
    )


def _http_call(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: dict | None = None,
) -> tuple[int, dict[str, str], bytes]:
    hdrs = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=15) as resp:
            return int(resp.status), {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        hmap = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
        exc.close()
        return int(exc.code), hmap, raw


class TestV2190UniversalMediaAnnotatorAndLinks(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="po-v2190-")
        self.base_dir = Path(self._tmp.name)
        self.server = StudioServer(self.base_dir, port=0, enabled=False)
        self.server.start(background_discovery=False)
        self.hdrs = {
            "X-PolyOffice-Token": self.server.backend.token,
            "Origin": self.server.base_url,
            "Content-Type": "application/json",
        }

    def tearDown(self):
        try:
            self.server.stop()
        finally:
            self._tmp.cleanup()

    def test_version_v2190(self):
        ver = tuple(int(x) for x in __version__.split("-")[0].split(".")[:3])
        self.assertGreaterEqual(ver, (2, 19, 0), msg=__version__)

    def _upload(self, filename: str, raw: bytes, mime: str = "") -> tuple[int, dict]:
        st, _, body = _http_call(
            f"{self.server.base_url}/api/attachments/upload",
            method="POST",
            headers=self.hdrs,
            body={
                "project": "Workspace",
                "filename": filename,
                "mime": mime,
                "data_b64": base64.b64encode(raw).decode("ascii"),
            },
        )
        return st, json.loads(body.decode("utf-8"))

    # 1) Word, PowerPoint, Excel, PDF & ZIP Extraction + Secret Scrubbing + Download Disposition
    def test_office_pdf_and_zip_upload_extraction_and_security(self):
        docx_raw = _make_docx_bytes([
            "TUBITAK 2209-B Proje Raporu",
            "Gizli ornek: sk-proj-AbCdEfGhIjKlMnOpQrStUvWxYz123456",
        ])
        pptx_raw = _make_pptx_bytes(["Sunum Kapak Basligi", "ASIC Mimari Diyagrami"])
        xlsx_raw = _make_xlsx_bytes([["Modul", "Durum"], ["ALU", "Dogrulandi"]])
        pdf_raw = _make_pdf_bytes("PolyOffice PDF Stream Metni 2026")
        zip_buf = io.BytesIO()
        with zipfile.ZipFile(zip_buf, "w") as zf:
            zf.writestr("src/core.v", "module core; endmodule")
            zf.writestr("docs/spec.md", "# Spec")

        st_d, res_d = self._upload("rapor.docx", docx_raw)
        st_p, res_p = self._upload("sunum.pptx", pptx_raw)
        st_x, res_x = self._upload("tablo.xlsx", xlsx_raw)
        st_f, res_f = self._upload("makale.pdf", pdf_raw)
        st_z, res_z = self._upload("paket.zip", zip_buf.getvalue())

        for code, obj in ((st_d, res_d), (st_p, res_p), (st_x, res_x), (st_f, res_f), (st_z, res_z)):
            self.assertEqual(code, 200, f"Upload failed: {obj}")

        self.assertEqual(res_d["attachment"]["kind"], "document")
        self.assertEqual(res_p["attachment"]["doc_type"], "pptx")
        self.assertEqual(res_x["attachment"]["doc_type"], "xlsx")
        self.assertEqual(res_f["attachment"]["doc_type"], "pdf")
        self.assertEqual(res_z["attachment"]["kind"], "archive")

        # Resolve all 5 into model prompt block and verify real text extracted + secret masked!
        ids = [r["attachment"]["id"] for r in (res_d, res_p, res_x, res_f, res_z)]
        pub, prompt_block, _ = self.server.backend.attachments.resolve_for_turn(ids, project="Workspace")
        self.assertEqual(len(pub), 5)
        self.assertIn("TUBITAK 2209-B Proje Raporu", prompt_block)
        self.assertNotIn("sk-proj-AbCdEfGhIjKlMnOpQrStUvWxYz123456", prompt_block)
        self.assertIn("[GİZLİ-ANAHTAR-MASKELENDİ]", prompt_block)
        self.assertIn("--- Slayt 2 ---", prompt_block)
        self.assertIn("ASIC Mimari Diyagrami", prompt_block)
        self.assertIn("ALU | Dogrulandi", prompt_block)
        self.assertIn("PolyOffice PDF Stream Metni 2026", prompt_block)
        self.assertIn("src/core.v", prompt_block)

        # Serving a document attachment MUST set Content-Disposition: attachment
        st_dl, hdr_dl, _ = _http_call(
            f"{self.server.base_url}{res_f['attachment']['url']}",
            headers=self.hdrs,
        )
        self.assertEqual(st_dl, 200)
        self.assertIn("attachment", hdr_dl.get("content-disposition", "").lower())

        # Executables MUST remain blocked
        st_exe, _ = self._upload("evil.exe", b"MZ\x90\x00" + b"\x00" * 64)
        self.assertEqual(st_exe, 400)

    # 2) Audio (MP3/WAV) & Video (MP4) Upload + HTTP 206 Range Seeking
    def test_audio_and_video_upload_with_http_range_206(self):
        mp3_raw = b"ID3\x03\x00\x00\x00\x00\x00\x10" + (b"\x00" * 128)
        mp4_raw = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2" + (b"\xaa" * 200)

        st_a, res_a = self._upload("kayit.mp3", mp3_raw, "audio/mpeg")
        st_v, res_v = self._upload("demo.mp4", mp4_raw, "video/mp4")
        self.assertEqual(st_a, 200, res_a)
        self.assertEqual(st_v, 200, res_v)
        self.assertEqual(res_a["attachment"]["kind"], "audio")
        self.assertEqual(res_v["attachment"]["kind"], "video")

        # HTTP Range request for video seeking -> 206 Partial Content with exact byte slice
        st_rng, hdr_rng, chunk = _http_call(
            f"{self.server.base_url}{res_v['attachment']['url']}",
            headers={**self.hdrs, "Range": "bytes=0-15"},
        )
        self.assertEqual(st_rng, 206)
        self.assertEqual(len(chunk), 16)
        self.assertEqual(chunk, mp4_raw[:16])
        self.assertIn("bytes 0-15/", hdr_rng.get("content-range", ""))

    # 3) Node.js Blue Link Extraction/XSS & Annotator Module Verification
    @unittest.skipUnless(shutil.which("node"), "Node.js not available on host")
    def test_blue_links_and_annotator_js_in_node(self):
        md_js = str((WEB_UI_DIR / "markdown.js").resolve())
        an_js = str((WEB_UI_DIR / "annotator.js").resolve())
        script = r"""
const assert = require('assert');
const md = require(process.argv[1]);
const an = require(process.argv[2]);

const urls = md.extractUrls('Bak: https://github.com/org/repo, ve https://example.com/a?x=1.');
assert.deepStrictEqual(urls, ['https://github.com/org/repo', 'https://example.com/a?x=1']);

const uHtml = md.formatUserTextWithLinks('<b>XSS</b> https://openai.com/docs\nikinci satir');
assert(!uHtml.includes('<b>XSS</b>'), 'User HTML must be escaped');
assert(uHtml.includes('&lt;b&gt;XSS&lt;/b&gt;'));
assert(uHtml.includes('class="md-link md-link-pill"'));
assert(uHtml.includes('href="https://openai.com/docs"'));
assert(uHtml.includes('<br>'));

assert(Array.isArray(an.COLORS) && an.COLORS.length >= 6);
assert.strictEqual(typeof an.open, 'function');
console.log('V2190_NODE_OK');
"""
        proc = subprocess.run(["node", "-e", script, md_js, an_js], capture_output=True, text=True, timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertIn("V2190_NODE_OK", proc.stdout)

        st_an, hdr_an, raw_an = _http_call(f"{self.server.base_url}/assets/annotator.js", headers=self.hdrs)
        self.assertEqual(st_an, 200)
        self.assertIn("javascript", hdr_an.get("content-type", ""))
        self.assertIn(b"PolyOfficeAnnotator", raw_an)

    # 4) Real-Browser SSE /api/events + Cross-Port Blocking + Plan & Observer Reconcile (v2.19.1)
    def test_real_browser_sse_and_plan_observer_reconcile(self):
        import time

        cookie = f"po_session={self.server.backend.token}"
        # Real Chromium/Edge EventSource sends Cookie + Sec-Fetch-Site: same-origin + Sec-Fetch-Mode: cors
        # WITHOUT X-PolyOffice-Client or Content-Type headers -> MUST connect cleanly with 200!
        req_sse = urllib.request.Request(
            f"{self.server.base_url}/api/events",
            headers={
                "Cookie": cookie,
                "Sec-Fetch-Site": "same-origin",
                "Sec-Fetch-Mode": "cors",
                "Accept": "text/event-stream",
            },
            method="GET",
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req_sse, timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            first_line = resp.readline().decode("utf-8", "replace")
            second_line = resp.readline().decode("utf-8", "replace")
            self.assertIn("event: hello", first_line)
            self.assertIn('"type": "hello"', second_line)

        # Cross-port same-site browser GET to /api/events MUST still be rejected with 401!
        st_bad_ss, _, _ = _http_call(
            f"{self.server.base_url}/api/events",
            headers={
                "Cookie": cookie,
                "Sec-Fetch-Site": "same-site",
                "Sec-Fetch-Mode": "cors",
            },
        )
        self.assertEqual(st_bad_ss, 401)

        # End-to-end Mock AI Plan + GET /api/plan/<id> status reconciliation
        st_p, _, raw_p = _http_call(
            f"{self.server.base_url}/api/plan/ai",
            method="POST",
            headers=self.hdrs,
            body={
                "project": "Demo",
                "goal": "Basit bir Python hesap makinesi tasarla",
                "manager_choice": {"account_id": "mock-local", "model": "mock-coder", "effort": "medium"},
                "confirmed": True,
            },
        )
        self.assertEqual(st_p, 200, raw_p)
        plan_id = json.loads(raw_p.decode("utf-8"))["plan_id"]
        final_st = {}
        for _ in range(40):
            st_chk, _, raw_chk = _http_call(f"{self.server.base_url}/api/plan/{plan_id}", headers=self.hdrs)
            self.assertEqual(st_chk, 200)
            final_st = json.loads(raw_chk.decode("utf-8"))
            if final_st.get("status") in ("done", "error", "cancelled"):
                break
            time.sleep(0.1)
        self.assertEqual(final_st.get("status"), "done", final_st)
        self.assertIsInstance(final_st.get("draft"), dict)

        # End-to-end Mock Observer (Danışman) + /api/observer history check
        active_proj = self.server.backend.bootstrap()["active_project"]
        st_o, _, raw_o = _http_call(
            f"{self.server.base_url}/api/observer/ask",
            method="POST",
            headers=self.hdrs,
            body={
                "project": active_proj,
                "prompt": "Projeyi kısaca özetle",
                "account_id": "mock-local",
                "model": "mock-coder",
                "effort": "medium",
                "confirmed": True,
            },
        )
        self.assertEqual(st_o, 200, raw_o)
        ask_id = json.loads(raw_o.decode("utf-8"))["ask_id"]
        found_msg = None
        for _ in range(40):
            st_oh, _, raw_oh = _http_call(
                f"{self.server.base_url}/api/observer?project={urllib.parse.quote(active_proj)}",
                headers=self.hdrs,
            )
            self.assertEqual(st_oh, 200)
            msgs = json.loads(raw_oh.decode("utf-8")).get("messages", [])
            found_msg = next((m for m in msgs if m.get("id") == ask_id), None)
            if found_msg:
                break
            time.sleep(0.1)
        self.assertIsNotNone(found_msg, "Observer answer should complete and persist")
        self.assertTrue(found_msg.get("text"))

        # Verify Light & Contrast theme CSS overrides ALL core root background tokens
        css_txt = "\n".join((WEB_UI_DIR / f).read_text(encoding="utf-8") for f in ("styles.css", "styles_views.css", "styles_enhancements.css"))
        light_idx = css_txt.find('html[data-theme="light"]')
        self.assertGreater(light_idx, 0)
        light_block = css_txt[light_idx : light_idx + 1200]
        for tok in ("color-scheme: light", "--bg-void", "--bg-canvas", "--bg-panel", "--bg-surface", "--bg-elevated", "--text-primary"):
            self.assertIn(tok, light_block, f"Light theme missing token {tok}")


if __name__ == "__main__":
    unittest.main()
