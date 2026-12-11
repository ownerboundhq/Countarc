"""Bounded text extraction for supplier documents. No network or business credentials."""
import io
import sys


def read(raw):
    if raw.startswith(b'%PDF-'):
        from pypdf import PdfReader
        pdf = PdfReader(io.BytesIO(raw))
        if pdf.is_encrypted or len(pdf.pages) > 10:
            return ''
        return '\n'.join(page.extract_text() for page in pdf.pages)
    if sys.argv[1] == 'eml':
        from email import policy
        from email.parser import BytesParser
        body = BytesParser(policy=policy.default).parsebytes(raw).get_body(('plain',))
        return body.get_content() if body else ''
    return ''


if __name__ == '__main__':
    if sys.platform.startswith('linux'):
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (384 << 20, 384 << 20))
        resource.setrlimit(resource.RLIMIT_CPU, (4, 4))
    text = read(sys.stdin.buffer.read(8000001))
    if len(text) <= 100000:
        sys.stdout.buffer.write(text.encode('utf-8'))
