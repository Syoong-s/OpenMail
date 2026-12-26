"""Exercise bounded offline rendering using tiny synthetic email and Office samples."""
import io
import unittest
from unittest.mock import patch
import zipfile

from maildesk import file_previews as files
from maildesk.document_content import reader_document
from maildesk.richtext import InertRichText


# ==========================================
# Function: Make resource limits observable without generating huge test attachments.
# Method: Lower production budgets locally and feed ordinary valid content plus malformed metadata.
# ==========================================
class PreviewLimitTests(unittest.TestCase):
    # ==========================================
    # Function: Avoid a second escaped copy of literal text when GTK will display the source.
    # Method: Require the native model to retain exact source and the HTML consumer to escape it.
    # ==========================================
    def test_text_source_does_not_require_markup(self):
        text = '普通文本 <test> & "example"\r\n'
        with patch.object(files.html, 'escape', side_effect=AssertionError('escaped native text')):
            model = files.preview('notes.txt', text.encode(), native_text=True)
        self.assertEqual((model.kind, model.source, model.pages[0][1]), ('text', text, ''))
        self.assertIn('&lt;test&gt;', files.preview('notes.txt', text.encode()).pages[0][1])
        for ext, kind in (('html', 'html'), ('md', 'markdown'), ('pdf', 'pdf')):
            self.assertEqual(files.preview('file.' + ext, text.encode(), native_text=True).kind, kind)

    # ==========================================
    # Function: Treat XML document types consistently across byte encodings.
    # Method: Parse benign documents with and without an empty declaration and verify structure limits.
    # ==========================================
    def test_xml_encoding_and_structure(self):
        for encoding in ('utf-8', 'utf-16', 'utf-16-le', 'utf-16-be'):
            with self.subTest(encoding=encoding):
                self.assertEqual(files.xml_root('<doc>正文</doc>'.encode(encoding)).text, '正文')
                with self.assertRaises(ValueError):
                    files.xml_root('<!DOCTYPE doc><doc/>'.encode(encoding))
        with patch.object(files, 'MAX_XML_DEPTH', 2), self.assertRaises(ValueError):
            files.xml_root(b'<a><b><c/></b></a>')
        with patch.object(files, 'MAX_XML_NODES', 2), self.assertRaises(ValueError):
            files.xml_root(b'<a><b/><b/></a>')

    # ==========================================
    # Function: Bound repeated decompression even when the package stores one small resource.
    # Method: Charge the same member twice and ensure exhausted image budgets do not read it.
    # ==========================================
    def test_package_read_limit(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w', zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('part', b'12345')
        with patch.object(files, 'MAX_PACKAGE_BYTES', 9):
            package = files.Package(data.getvalue())
            self.addCleanup(package.zip.close)
            package.image_budget = 3
            self.assertEqual(package.image('part'), '')
            self.assertEqual(package.read('part'), b'12345')
            with self.assertRaises(ValueError):
                package.read('part')

    # ==========================================
    # Function: Account for markup, UTF-8 and entity expansion at the exact worksheet boundary.
    # Method: Reuse a small shared string and verify an insufficient budget stops before all cells are escaped.
    # ==========================================
    def test_grid_budget_is_incremental(self):
        row = ['中文 & <example>'] * 20
        rendered = files.grid([row])
        size = len(rendered.encode())
        self.assertEqual(files.grid([row], size), rendered)
        self.assertIsNone(files.grid([row], size - 1))
        with patch.object(files.html, 'escape', wraps=files.html.escape) as escape:
            self.assertIsNone(files.grid([row] * 20, size))
            self.assertLessEqual(escape.call_count, 20)
        self.assertEqual(files.column_index('XFD10'), 16383)
        self.assertEqual(files.column_index('ABCD10'), 16384)

    # ==========================================
    # Function: Preserve ordinary workbook display and report a limit without producing a partial sheet.
    # Method: Render a small OOXML workbook with a zero row, a valid shared string and an invalid index.
    # ==========================================
    def test_workbook_shared_strings(self):
        data = io.BytesIO()
        ns = files.NS['s']
        with zipfile.ZipFile(data, 'w') as archive:
            archive.writestr('xl/workbook.xml',
                             f'<workbook xmlns="{ns}" xmlns:r="{files.NS["r"]}"><sheets>'
                             '<sheet r:id="one" name="Sheet 1"/></sheets></workbook>')
            archive.writestr('xl/_rels/workbook.xml.rels',
                             '<Relationships><Relationship Id="one" Target="sheet.xml"/></Relationships>')
            archive.writestr('xl/sharedStrings.xml', f'<sst xmlns="{ns}"><si><t>Data &amp; more</t></si></sst>')
            archive.writestr('xl/sheet.xml', f'<worksheet xmlns="{ns}"><sheetData><row r="0"/>'
                             '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>invalid</v></c></row>'
                             '</sheetData></worksheet>')
        document = files.preview('file.xlsx', data.getvalue())
        self.assertEqual(document.pages[0][0], 'Sheet 1')
        self.assertEqual(document.pages[0][1].count('Data &amp; more'), 1)
        with patch.object(files, 'MAX_GRID_BYTES', 256):
            self.assertIn('12 MB', files.preview('file.xlsx', data.getvalue()).pages[0][1])

    # ==========================================
    # Function: Constrain duplicated inline references without suppressing first uses or nearby text.
    # Method: Allow a single repeat and verify both distinct image anchors remain usable.
    # ==========================================
    def test_duplicate_inline_images_have_a_shared_budget(self):
        uri = 'data:image/png;base64,AAAA'
        images = [{'index': index, 'cid': cid, 'uri': uri, 'name': 'photo.png'}
                  for index, cid in enumerate(('first', 'second'))]
        source = '<img src="cid:first">' * 10 + '<img src="cid:second">end of message'
        with patch('maildesk.document_content.REPEATED_IMAGE_BYTES', len(uri)):
            result = reader_document(source, images=images)
        self.assertEqual(result.count(uri), 3)
        for index in (0, 1):
            self.assertEqual(result.count(f'id="mail-image-{index}"'), 1)
        self.assertIn('end of message', result)

    # ==========================================
    # Function: Keep visible email content readable despite malformed URL and alt attributes.
    # Method: Drop invalid links and images under both remote image policies and keep normal links.
    # ==========================================
    def test_invalid_links_do_not_abort_rendering(self):
        source = ('<img src="https://[invalid" alt><a href="https://example.invalid:abc">text</a>'
                  '<a href="https://user@example.invalid">ignored</a><a href="https://example.invalid/ok">ok</a>')
        for remote in (False, True):
            result = reader_document(source, remote_images=remote)
            self.assertIn('text', result)
            self.assertIn('href="https://example.invalid/ok"', result)
            self.assertNotIn('[invalid', result)
            self.assertNotIn('user@', result)
            self.assertNotIn('invalid:abc', result)
        parser = InertRichText()
        parser.feed(source)
        self.assertIn('text', ''.join(parser.parts))
