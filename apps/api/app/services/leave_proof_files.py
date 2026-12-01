"""识别服务器实际收到的文件类型，并保留原名、原字节。"""
import re
from pathlib import PurePath
import unicodedata
from zlib import crc32

from app.services.leave_proofs import LeaveProofError

MAX_BYTES = 5 * 1024 * 1024
FORMATS = {'.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png', '.pdf': 'application/pdf'}


def _png(data):
    if not data.startswith(b'\x89PNG\r\n\x1a\n'):
        return False
    i, image_data = 8, False
    while i + 12 <= len(data):
        size = int.from_bytes(data[i:i + 4], 'big')
        kind = data[i + 4:i + 8]
        end = i + 8 + size
        if end + 4 > len(data) or crc32(data[i + 4:end]) != int.from_bytes(data[end:end + 4], 'big'):
            return False
        if i == 8 and (kind != b'IHDR' or size != 13 or not all(
                int.from_bytes(data[n:n + 4], 'big') for n in (i + 8, i + 12))):
            return False
        if kind == b'IDAT' and size:
            image_data = True
        if kind == b'IEND':
            return size == 0 and image_data and end + 4 == len(data)
        i = end + 4
    return False


def _jpeg(data):
    if not data.startswith(b'\xff\xd8') or not data.endswith(b'\xff\xd9'):
        return False
    i, frame = 2, False
    while i + 4 <= len(data) and data[i] == 255:
        while i < len(data) and data[i] == 255:
            i += 1
        if i + 3 > len(data):
            return False
        marker = data[i]
        size = int.from_bytes(data[i + 1:i + 3], 'big')
        if size < 2 or i + 1 + size > len(data):
            return False
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            frame = size >= 8
        if marker == 0xDA:
            return frame and size >= 6 and i + 1 + size < len(data) - 2
        i += 1 + size
    return False


def _pdf(data):
    if not re.match(rb'%PDF-(?:1\.[0-7]|2\.0)(?:\r|\n)', data):
        return False
    trailer = re.search(rb'startxref\s+(\d{1,10})\s+%%EOF\s*$', data[-2048:])
    if not trailer:
        return False
    start = int(trailer.group(1))
    return 0 < start < len(data) and (
        data.startswith(b'xref', start) or bool(re.match(rb'\d+\s+\d+\s+obj\b', data[start:start + 80])))


def identify(filename, data):
    if (not isinstance(filename, str) or not filename.strip() or len(filename) > 180
            or '/' in filename or '\\' in filename or any(unicodedata.category(c).startswith('C') for c in filename)):
        raise LeaveProofError('文件名无效，请使用不含路径或控制符的简短文件名')
    media = FORMATS.get(PurePath(filename).suffix.lower())
    if media is None:
        raise LeaveProofError('请上传 PDF、JPEG 或 PNG 文件')
    if not data:
        raise LeaveProofError('文件没有内容，请重新选择')
    checks = {'image/png': _png, 'image/jpeg': _jpeg, 'application/pdf': _pdf}
    if not checks[media](data):
        raise LeaveProofError('文件内容不完整或与扩展名不符，请重新选择 PDF、JPEG 或 PNG 原件')
    return media
