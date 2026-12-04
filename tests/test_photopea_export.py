"""Unit tests and live Photopea PSD verification tests for exact font size & DPI fidelity."""
import hashlib
import math
import os
import sys
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import MagicMock

from PIL import Image, ImageDraw
from psd_tools import PSDImage
from psd_tools.api.layers import PixelLayer
from psd_tools.constants import Resource
from psd_tools.psd.image_resources import ImageResource, ResoulutionInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import manhwa_ocr as core
import photopea_export as ppa
import photoshop_export as pe
import psd_import
from text_layout import CHARACTER_STYLE, FONT_NAME, FONT_POSTSCRIPT, validate_layer


def _make_dpi_source_psd(dest: Path, dpi: int, width: int = 900, height: int = 700) -> Image.Image:
    im = Image.new('RGB', (width, height), (235, 240, 245))
    draw = ImageDraw.Draw(im)
    draw.ellipse((40, 40, 460, 260), fill=(255, 255, 255), outline=(20, 20, 20), width=4)
    draw.ellipse((440, 320, 860, 650), fill=(255, 255, 255), outline=(20, 20, 20), width=4)

    psd = PSDImage.new('RGB', (width, height), color=(255, 255, 255))
    bg = PixelLayer.frompil(im, psd, name='Background')
    bg.visible = False
    psd.append(bg)
    inpaint = PixelLayer.frompil(im, psd, name='inpaint')
    inpaint.visible = True
    psd.append(inpaint)

    fixed_dpi = int(round(float(dpi) * 65536))
    ri = ResoulutionInfo(
        horizontal=fixed_dpi,
        horizontal_unit=1,
        width_unit=2,
        vertical=fixed_dpi,
        vertical_unit=1,
        height_unit=2,
    )
    psd.image_resources[Resource.RESOLUTION_INFO] = ImageResource(key=Resource.RESOLUTION_INFO, data=ri)
    psd.save(str(dest))
    return im


def _make_bubble_with_text_layer(
    *,
    bid: str,
    text: str,
    font_size: float,
    small_box: list[float],
    alignment: str = 'center',
) -> core.Bubble:
    bx = [int(round(v)) for v in small_box]
    b = core.Bubble(
        id=bid,
        box=bx,
        text=text,
        translation=text,
        score=1.0,
        engine='PSD',
        font_choice=FONT_NAME,
        custom_size=round(font_size),
    )
    layer = {
        'text': text,
        'translation': text.strip(),
        'box': [float(v) for v in small_box],
        'editor_box': [float(v) for v in small_box],
        'text_size': [float(small_box[2] - small_box[0]), float(small_box[3] - small_box[1])],
        'bubble_box': list(bx),
        'bubble_quad': [],
        'font': FONT_POSTSCRIPT,
        'font_choice': FONT_NAME,
        'font_size': float(font_size),
        'custom_size': round(font_size),
        'custom_width': 0,
        'text_offset': [],
        'rotation': 0.0,
        'custom_rotation': None,
        'color': [0, 0, 0],
        'alignment': alignment,
        'auto_leading': True,
        'manual_position': True,
        'manual_size': True,
        'psd_imported': True,
        **CHARACTER_STYLE,
    }
    validate_layer(layer)
    b.text_layer = layer
    return b


def _read_effective_font_size_px(type_layer) -> float:
    ss = type_layer.engine_dict['StyleRun']['RunArray'][0]['StyleSheet']['StyleSheetData']
    raw_fs = float(ss.get('FontSize', 0.0) or 0.0)
    tr = tuple(float(v) for v in (getattr(type_layer, 'transform', None) or (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)))
    scale_y = math.hypot(tr[2], tr[3]) if len(tr) >= 4 else 1.0
    if not math.isfinite(scale_y) or scale_y <= 1e-4:
        scale_y = 1.0
    return raw_fs * scale_y


class PhotopeaScriptUnitTests(unittest.TestCase):
    def test_pass1_and_pass2_scripts_preserve_exact_font_size_and_center(self):
        payload = {
            'font': FONT_POSTSCRIPT,
            'source_psd': True,
            'inpaint_layer_name': 'inpaint',
            'has_inpaint_replace': False,
            'patches': [],
            'texts': [
                {
                    'id': 'big89',
                    'name': 'TEXT 001 - big89',
                    'text': 'คำขยายใหญ่!',
                    'font': FONT_POSTSCRIPT,
                    'font_size': 89.0,
                    'box': [150.0, 120.0, 270.0, 180.0],
                    'center': [210.0, 150.0],
                    'color': [0, 0, 0],
                    'alignment': 'center',
                    'rotation': 0.0,
                },
                {
                    'id': 'lines46',
                    'name': 'TEXT 002 - lines46',
                    'text': 'บรรทัดหนึ่ง\nบรรทัดสอง\nบรรทัดสาม',
                    'font': FONT_POSTSCRIPT,
                    'font_size': 46.0,
                    'box': [540.0, 420.0, 680.0, 480.0],
                    'center': [610.0, 450.0],
                    'color': [0, 0, 0],
                    'alignment': 'center',
                    'rotation': 0.0,
                },
            ],
        }
        pass1 = ppa._photopea_build_pass1_script(payload)
        pass2 = ppa._photopea_build_pass2_script(payload)

        self.assertIn('mainDoc.resolution', pass1)
        self.assertIn("new UnitValue(sizePx, 'px')", pass1)
        self.assertIn('doc.resolution', pass2)
        self.assertIn('size * (72.0 / docRes)', pass2)
        self.assertIn('targetCx - (b[0] + b[2]) / 2', pass2)
        self.assertIn('targetCy - (b[1] + b[3]) / 2', pass2)
        # Ensure all auto-shrink heuristics are gone
        for forbidden in ('fitW', 'fitH', 'bestBounds', 'var low = 8'):
            self.assertNotIn(forbidden, pass2)

    def test_prepare_job_never_shrinks_89px_or_3line_46px_when_larger_than_old_box(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_psd = root / 'sample_300dpi.psd'
            im = _make_dpi_source_psd(src_psd, dpi=300)
            img_path = root / 'orig.png'
            im.save(img_path)

            b_89 = _make_bubble_with_text_layer(
                bid='big89',
                text='คำขยาย 89px!',
                font_size=89.0,
                small_box=[160.0, 110.0, 280.0, 170.0],  # intentionally small 120x60 box
            )
            b_46 = _make_bubble_with_text_layer(
                bid='lines46',
                text='บรรทัดที่หนึ่ง\nบรรทัดที่สอง\nบรรทัดที่สาม',
                font_size=46.0,
                small_box=[550.0, 430.0, 680.0, 485.0],  # intentionally small 130x55 box
            )
            page = core.Page(
                path=str(img_path),
                bubbles=[b_89, b_46],
                processed=True,
                clean_path=str(img_path),
                source_psd_path=str(src_psd),
                inpaint_layer_name='inpaint',
            )
            job = pe.prepare_job(root / 'stage', im, page, include_text=True)
            self.assertEqual(len(job['texts']), 2)
            t89 = next(t for t in job['texts'] if t['id'] == 'big89')
            t46 = next(t for t in job['texts'] if t['id'] == 'lines46')
            self.assertEqual(t89['font_size'], 89.0)
            self.assertEqual(t89['center'], [220.0, 140.0])
            self.assertEqual(t46['font_size'], 46.0)
            self.assertEqual(t46['text'], 'บรรทัดที่หนึ่ง\nบรรทัดที่สอง\nบรรทัดที่สาม')
            self.assertEqual(t46['center'], [615.0, 457.5])


def _write_synthetic_large_binary(dest: Path, total_bytes: int) -> str:
    """Create a deterministic multi-chunk binary file (PSD header + zero runs + pseudo-random blocks)."""
    h = hashlib.sha256()
    header = b'8BPS\x00\x01\x00\x00\x00\x00\x00\x00'
    # Mix zero blocks (worst-case CDP JSON expansion) and non-zero binary pattern blocks.
    pattern = bytes((i * 131 + 17) & 0xFF for i in range(65536))
    zero_block = b'\x00' * 65536
    written = 0
    with dest.open('wb') as f:
        f.write(header)
        h.update(header)
        written += len(header)
        block_idx = 0
        while written < total_bytes:
            rem = total_bytes - written
            base = zero_block if (block_idx % 3 == 0) else pattern
            if block_idx % 3 == 1:
                tag = block_idx.to_bytes(4, 'big')
                chunk = (tag + base[4:])[:rem]
            else:
                chunk = base[:rem]
            f.write(chunk)
            h.update(chunk)
            written += len(chunk)
            block_idx += 1
    return h.hexdigest()


class PhotopeaChunkedBinaryTransferTests(unittest.TestCase):
    def test_host_html_and_session_enforce_8mb_chunking_and_clear_buffers(self):
        self.assertEqual(ppa.MAX_TRANSFER_CHUNK_BYTES, 8 * 1024 * 1024)
        self.assertLessEqual(ppa.TRANSFER_CHUNK_BYTES, ppa.MAX_TRANSFER_CHUNK_BYTES)
        # Host HTML must never convert full binary PSDs to Base64 or Array.from JSON arrays
        self.assertNotIn('Array.from', ppa.HOST_HTML)
        self.assertNotIn('btoa(', ppa.HOST_HTML)
        self.assertIn('const MAX_CHUNK_BYTES = 8 * 1024 * 1024;', ppa.HOST_HTML)
        self.assertIn("iframe.contentWindow.postMessage(buf, '*', [buf]);", ppa.HOST_HTML)
        for release_stmt in (
            'chunkBuf = null;',
            'assembled = null;',
            'chunk = null;',
            'view = null;',
            'buf = null;',
            'res.buffers.length = 0;',
        ):
            self.assertIn(release_stmt, ppa.HOST_HTML)

        # Session clamps chunk_bytes to <= 8 MB and passes only metadata to page.evaluate()
        sess = ppa.PhotopeaSession(chunk_bytes=64 * 1024 * 1024)
        self.assertEqual(sess.chunk_bytes, ppa.MAX_TRANSFER_CHUNK_BYTES)

        with tempfile.TemporaryDirectory() as tmp:
            sample = Path(tmp) / 'sample.psd'
            sample.write_bytes(b'8BPS' + b'\x01' * 1024)
            sess._server = ppa._create_transfer_server()
            try:
                sess._host = f'http://127.0.0.1:{sess._server.server_port}' + sess._server.prefix
                sess._page = MagicMock()
                sess._page.evaluate.return_value = {'echoes': [], 'bufferCount': 0, 'chunksSent': 1, 'totalBytes': 1028}
                sess._send_asset('sample.psd', sample, 'application/octet-stream')
                eval_args = sess._page.evaluate.call_args[0][1]
                self.assertEqual(eval_args[1], 1028)
                self.assertLessEqual(eval_args[2], ppa.MAX_TRANSFER_CHUNK_BYTES)
                # Ensure no raw binary / base64 payload was passed via page.evaluate
                for arg in eval_args:
                    self.assertNotIsInstance(arg, (bytes, bytearray, list))
            finally:
                sess._server.server_close()

    def test_chunked_binary_transfer_30mb_inbound_outbound_sha256_and_8mb_cap(self):
        total_size = 30 * 1024 * 1024 + 12345  # ~30 MB (non-aligned across 4 MB & 8 MB chunk boundaries)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_file = root / 'source_30mb.psd'
            out_file = root / 'output_30mb.psd'
            expected_sha256 = _write_synthetic_large_binary(src_file, total_size)

            server = ppa._create_transfer_server()
            server_thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
            server_thread.start()
            try:
                port = server.server_port
                asset_route = server.prefix + 'asset/source_30mb.psd'
                result_route = server.prefix + 'result'
                server.assets[asset_route] = (src_file, 'application/octet-stream')
                server.output = out_file

                # 1) Verify CORS & Private-Network Access headers on OPTIONS preflight
                conn = HTTPConnection('127.0.0.1', port, timeout=15)
                try:
                    conn.request('OPTIONS', asset_route)
                    opt_resp = conn.getresponse()
                    opt_resp.read()
                    self.assertEqual(opt_resp.status, 204)
                    self.assertEqual(opt_resp.getheader('Access-Control-Allow-Origin'), '*')
                    self.assertEqual(opt_resp.getheader('Access-Control-Allow-Private-Network'), 'true')

                    # 2) Verify server strictly rejects any > 8 MB single GET or POST with 413
                    conn.request('GET', asset_route)
                    big_get = conn.getresponse()
                    big_get.read()
                    self.assertEqual(big_get.status, 413)

                    conn.request('GET', f'{asset_route}?offset=0&length={ppa.MAX_TRANSFER_CHUNK_BYTES + 1}')
                    over_get = conn.getresponse()
                    over_get.read()
                    self.assertEqual(over_get.status, 413)

                    # 3) Inbound transfer (Python -> Browser): fetch 30 MB in <= 8 MB chunks & verify SHA-256
                    chunk_size = ppa.TRANSFER_CHUNK_BYTES
                    self.assertLessEqual(chunk_size, ppa.MAX_TRANSFER_CHUNK_BYTES)
                    assembled = bytearray(total_size)
                    offset = 0
                    idx = 0
                    while offset < total_size:
                        length = min(chunk_size, total_size - offset)
                        conn.request('GET', f'{asset_route}?offset={offset}&length={length}&chunk={idx}')
                        resp = conn.getresponse()
                        data = resp.read()
                        self.assertEqual(resp.status, 200)
                        self.assertEqual(resp.getheader('Access-Control-Allow-Origin'), '*')
                        self.assertEqual(resp.getheader('Access-Control-Allow-Private-Network'), 'true')
                        self.assertEqual(len(data), length)
                        assembled[offset:offset + length] = data
                        offset += length
                        idx += 1

                    self.assertGreater(len(server.inbound_chunks), 1)
                    self.assertTrue(all(1 <= c <= ppa.MAX_TRANSFER_CHUNK_BYTES for c in server.inbound_chunks))
                    self.assertEqual(sum(server.inbound_chunks), total_size)
                    self.assertEqual(hashlib.sha256(assembled).hexdigest(), expected_sha256)

                    # 4) Verify > 8 MB single POST is rejected with 413
                    conn.request(
                        'POST',
                        f'{result_route}?index=0&total=1&offset=0&total_size={ppa.MAX_TRANSFER_CHUNK_BYTES + 1}',
                        body=b'',
                        headers={'Content-Length': str(ppa.MAX_TRANSFER_CHUNK_BYTES + 1)},
                    )
                    over_post = conn.getresponse()
                    over_post.read()
                    self.assertEqual(over_post.status, 413)
                finally:
                    conn.close()

                # 5) Outbound transfer (Browser -> Python disk): POST 30 MB in <= 8 MB chunks & verify SHA-256
                conn2 = HTTPConnection('127.0.0.1', port, timeout=30)
                try:
                    chunk_size_out = ppa.MAX_TRANSFER_CHUNK_BYTES  # test exact 8 MB ceiling too
                    total_chunks = math.ceil(total_size / chunk_size_out)
                    offset = 0
                    for ci in range(total_chunks):
                        end = min(total_size, offset + chunk_size_out)
                        part = bytes(assembled[offset:end])
                        conn2.request(
                            'POST',
                            f'{result_route}?index={ci}&total={total_chunks}&offset={offset}&total_size={total_size}',
                            body=part,
                            headers={
                                'Content-Type': 'application/octet-stream',
                                'X-Chunk-Index': str(ci),
                                'X-Chunk-Count': str(total_chunks),
                                'X-Chunk-Offset': str(offset),
                                'X-Total-Size': str(total_size),
                            },
                        )
                        post_resp = conn2.getresponse()
                        post_resp.read()
                        self.assertEqual(post_resp.status, 200)
                        self.assertEqual(post_resp.getheader('Access-Control-Allow-Origin'), '*')
                        self.assertEqual(post_resp.getheader('Access-Control-Allow-Private-Network'), 'true')
                        offset = end
                finally:
                    conn2.close()

                self.assertGreater(len(server.outbound_chunks), 1)
                self.assertTrue(all(1 <= c <= ppa.MAX_TRANSFER_CHUNK_BYTES for c in server.outbound_chunks))
                self.assertEqual(sum(server.outbound_chunks), total_size)
                self.assertTrue(out_file.is_file())
                self.assertFalse(out_file.with_name(out_file.name + '.part').exists())
                self.assertEqual(out_file.stat().st_size, total_size)

                actual_sha = hashlib.sha256()
                with out_file.open('rb') as f:
                    for block in iter(lambda: f.read(1024 * 1024), b''):
                        actual_sha.update(block)
                self.assertEqual(actual_sha.hexdigest(), expected_sha256)
            finally:
                server.shutdown()
                server_thread.join(timeout=2.0)
                server.server_close()


@unittest.skipUnless(
    os.environ.get('TEST_PHOTOPEA_LIVE') == '1' or os.environ.get('TEST_STUDIO_BROWSER') == '1',
    'Requires Playwright browser (set TEST_PHOTOPEA_LIVE=1 or TEST_STUDIO_BROWSER=1)',
)
class PhotopeaBrowserChunkedRoundTripTests(unittest.TestCase):
    def test_playwright_host_html_30mb_roundtrip_and_100mb_zero_no_err_string_too_long(self):
        mock_iframe_html = b"""<!doctype html>
<html><body><script>
let stored = null;
window.addEventListener('message', (e) => {
  if (e.data instanceof ArrayBuffer) {
    stored = e.data;
    window.parent.postMessage('ASSET_RX:' + stored.byteLength, '*');
    window.parent.postMessage('done', '*');
  } else if (e.data === 'ECHO_STORED') {
    const out = stored;
    stored = null;
    window.parent.postMessage(out, '*', [out]);
    window.parent.postMessage('ECHO_OK', '*');
    window.parent.postMessage('done', '*');
  } else if (e.data === 'EMIT_100MB_ZERO') {
    const big = new ArrayBuffer(100 * 1024 * 1024);
    const u8 = new Uint8Array(big);
    u8[0] = 0x38; u8[1] = 0x42; u8[2] = 0x50; u8[3] = 0x53; // 8BPS
    window.parent.postMessage(big, '*', [big]);
    window.parent.postMessage('ZERO100_OK', '*');
    window.parent.postMessage('done', '*');
  }
});
window.parent.postMessage('done', '*');
</script></body></html>"""

        class _MockPhotopeaHandler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(mock_iframe_html)))
                self.end_headers()
                self.wfile.write(mock_iframe_html)

        mock_srv = ThreadingHTTPServer(('127.0.0.1', 0), _MockPhotopeaHandler)
        mock_thread = threading.Thread(target=mock_srv.serve_forever, args=(0.02,), daemon=True)
        mock_thread.start()
        try:
            mock_url = f'http://127.0.0.1:{mock_srv.server_port}/mock_pp.html'
            total_size = 32 * 1024 * 1024 + 4099  # ~32 MB (> 4 chunks at 8 MB, > 8 chunks at 4 MB)
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                src_psd = root / 'in_32mb.psd'
                out_psd = root / 'out_32mb.psd'
                out_100mb = root / 'out_100mb.psd'
                expected_sha = _write_synthetic_large_binary(src_psd, total_size)

                with ppa.PhotopeaSession(url=mock_url, timeout_ms=120000) as session:
                    session._server.output = out_psd
                    send_res = session._send_asset('in_32mb.psd', src_psd, 'application/octet-stream')
                    self.assertIn(f'ASSET_RX:{total_size}', send_res.get('echoes', []))
                    self.assertGreater(send_res.get('chunksSent', 0), 1)

                    run_res = session._run_script('ECHO_STORED')
                    self.assertIn('ECHO_OK', run_res.get('echoes', []))
                    self.assertEqual(run_res.get('uploaded'), 1)
                    self.assertGreater(run_res.get('chunksUploaded', 0), 1)

                    self.assertGreater(len(session._server.inbound_chunks), 1)
                    self.assertTrue(all(1 <= c <= ppa.MAX_TRANSFER_CHUNK_BYTES for c in session._server.inbound_chunks))
                    self.assertGreater(len(session._server.outbound_chunks), 1)
                    self.assertTrue(all(1 <= c <= ppa.MAX_TRANSFER_CHUNK_BYTES for c in session._server.outbound_chunks))

                    self.assertTrue(out_psd.is_file())
                    self.assertEqual(out_psd.stat().st_size, total_size)
                    actual_sha = hashlib.sha256()
                    with out_psd.open('rb') as f:
                        for block in iter(lambda: f.read(1024 * 1024), b''):
                            actual_sha.update(block)
                    self.assertEqual(actual_sha.hexdigest(), expected_sha)

                    # Also prove 100 MB all-zero outbound PSD never triggers ERR_STRING_TOO_LONG in PipeTransport2!
                    session._server.outbound_chunks.clear()
                    session._server.output = out_100mb
                    res100 = session._run_script('EMIT_100MB_ZERO')
                    self.assertIn('ZERO100_OK', res100.get('echoes', []))
                    self.assertEqual(res100.get('uploaded'), 1)
                    self.assertTrue(all(1 <= c <= ppa.MAX_TRANSFER_CHUNK_BYTES for c in session._server.outbound_chunks))
                    self.assertEqual(out_100mb.stat().st_size, 100 * 1024 * 1024)
                    with out_100mb.open('rb') as f:
                        self.assertEqual(f.read(4), b'8BPS')
        finally:
            mock_srv.shutdown()
            mock_thread.join(timeout=2.0)
            mock_srv.server_close()


@unittest.skipUnless(
    os.name == 'nt' and os.environ.get('TEST_PHOTOPEA_LIVE') == '1',
    'Live Photopea verification test (set TEST_PHOTOPEA_LIVE=1 to run against Photopea)',
)
class PhotopeaLiveDpiFontSizeTests(unittest.TestCase):
    def test_live_photopea_export_72_96_300_dpi_exact_89px_and_3line_46px(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bbox_heights_89 = {}
            bbox_heights_46 = {}

            with ppa.PhotopeaSession(timeout_ms=120000) as session:
                for dpi in (72, 96, 300):
                    with self.subTest(dpi=dpi):
                        src_psd = root / f'source_{dpi}dpi.psd'
                        out_psd = root / f'exported_{dpi}dpi.psd'
                        im = _make_dpi_source_psd(src_psd, dpi=dpi)
                        img_path = root / f'orig_{dpi}.png'
                        im.save(img_path)

                        # Intentionally give small boxes smaller than actual rendered 89px & 3-line 46px text
                        b_89 = _make_bubble_with_text_layer(
                            bid='big89',
                            text='คำขยาย 89px!',
                            font_size=89.0,
                            small_box=[190.0, 120.0, 310.0, 180.0],  # center = (250, 150)
                        )
                        b_46 = _make_bubble_with_text_layer(
                            bid='lines46',
                            text='บรรทัดที่หนึ่ง\nบรรทัดที่สอง\nบรรทัดที่สาม',
                            font_size=46.0,
                            small_box=[560.0, 450.0, 700.0, 510.0],  # center = (630, 480)
                        )
                        page = core.Page(
                            path=str(img_path),
                            bubbles=[b_89, b_46],
                            processed=True,
                            clean_path=str(img_path),
                            source_psd_path=str(src_psd),
                            inpaint_layer_name='inpaint',
                        )

                        report = pe.export_psd(
                            im,
                            page,
                            out_psd,
                            include_text=True,
                            backend='photopea',
                            session=session,
                        )
                        self.assertTrue(out_psd.is_file())
                        self.assertAlmostEqual(float(report.get('resolution', 0)), float(dpi), delta=0.5)

                        # Inspect binary PSD with psd-tools
                        psd = PSDImage.open(str(out_psd))
                        self.assertAlmostEqual(psd_import._extract_psd_dpi(psd), float(dpi), delta=0.5)
                        type_layers = [l for l in psd.descendants() if l.kind == 'type' and l.is_visible()]
                        self.assertEqual(len(type_layers), 2)

                        lyr_89 = next(l for l in type_layers if 'big89' in l.name)
                        lyr_46 = next(l for l in type_layers if 'lines46' in l.name)

                        actual_px_89 = _read_effective_font_size_px(lyr_89)
                        actual_px_46 = _read_effective_font_size_px(lyr_46)

                        # Must match 89px and 46px within ±1px (NEVER shrunk to ~60pt or ~27pt!)
                        self.assertAlmostEqual(actual_px_89, 89.0, delta=1.0, msg=f'DPI={dpi} 89px shrunk to {actual_px_89}')
                        self.assertAlmostEqual(actual_px_46, 46.0, delta=1.0, msg=f'DPI={dpi} 46px shrunk to {actual_px_46}')

                        # All 3 lines must survive intact
                        txt_46 = lyr_46.text.replace('\r\n', '\n').replace('\r', '\n').strip()
                        self.assertEqual(txt_46.count('\n'), 2, msg=f'Expected 3 lines, got: {txt_46!r}')

                        # Center placement must match Studio UI target centers (250, 150) & (630, 480)
                        b89 = lyr_89.bbox
                        b46 = lyr_46.bbox
                        self.assertGreater(b89[2] - b89[0], 100)
                        self.assertGreater(b89[3] - b89[1], 30)
                        self.assertGreater(b46[3] - b46[1], 80)
                        self.assertAlmostEqual((b89[0] + b89[2]) * 0.5, 250.0, delta=3.0)
                        self.assertAlmostEqual((b89[1] + b89[3]) * 0.5, 150.0, delta=3.0)
                        self.assertAlmostEqual((b46[0] + b46[2]) * 0.5, 630.0, delta=3.0)
                        self.assertAlmostEqual((b46[1] + b46[3]) * 0.5, 480.0, delta=3.0)

                        bbox_heights_89[dpi] = b89[3] - b89[1]
                        bbox_heights_46[dpi] = b46[3] - b46[1]

                        # Re-import exported PSD with psd_import -> 1:1 round-trip size!
                        reimported = psd_import.import_psd_file(out_psd, root / f'reimp_{dpi}')
                        self.assertEqual(len(reimported.bubbles), 2)
                        rb_89 = next(b for b in reimported.bubbles if '89px' in b.translation)
                        rb_46 = next(b for b in reimported.bubbles if 'บรรทัดที่สาม' in b.translation)
                        self.assertAlmostEqual(rb_89.text_layer['font_size'], 89.0, delta=1.0)
                        self.assertAlmostEqual(rb_46.text_layer['font_size'], 46.0, delta=1.0)
                        self.assertAlmostEqual(rb_89.text_layer['psd_dpi'], float(dpi), delta=0.5)

            # Rendered pixel heights must be identical across 72, 96, and 300 DPI (within ±2px)!
            self.assertLessEqual(max(bbox_heights_89.values()) - min(bbox_heights_89.values()), 2)
            self.assertLessEqual(max(bbox_heights_46.values()) - min(bbox_heights_46.values()), 2)


if __name__ == '__main__':
    unittest.main()
