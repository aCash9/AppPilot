"""Read RGB(A) simulator PNGs. Persist only exact region digests, never pixels."""
import hashlib
import struct
import zlib


def require(condition, message):
    if not condition:
        raise ValueError(message)


class Frame:
    def __init__(self, path):
        self.path = path
        data = path.read_bytes()
        require(data.startswith(b'\x89PNG\r\n\x1a\n'), 'Expected a PNG screenshot')
        offset = 8
        blocks = []
        while offset + 12 <= len(data):
            length, kind = struct.unpack_from('>I4s', data, offset)
            end = offset + 8 + length
            require(end + 4 <= len(data) and zlib.crc32(data[offset+4:end]) ==
                    struct.unpack_from('>I', data, end)[0], 'Damaged screenshot')
            chunk = data[offset+8:end]
            if kind == b'IHDR':
                w, h, depth, color, compression, method, interlace = struct.unpack('>IIBBBBB', chunk)
                require(0 < w * h <= 20000000 and depth in (8, 16) and color in (2, 6)
                        and not (compression or method or interlace), 'Need non-interlaced RGB(A) PNG')
                self.size = (w, h)
                self.pixel_bytes = (3 if color == 2 else 4) * (depth // 8)
            elif kind == b'IDAT':
                blocks.append(chunk)
            elif kind == b'IEND':
                break
            offset = end + 4
        else:
            raise ValueError('Incomplete screenshot')
        require(blocks and hasattr(self, 'size'), 'Missing PNG data')
        self.blocks = b''.join(blocks)
        self.rows = []

    def region(self, box):
        require(isinstance(box, list) and len(box) == 4 and all(type(i) is int for i in box),
                'Use [left,top,width,height] in original screenshot pixels')
        x, y, w, h = box
        width, height = self.size
        require(x >= 0 and y >= 0 and w > 0 and h > 0 and x+w <= width and y+h <= height,
                'Region outside screenshot')
        c = self.pixel_bytes
        stride = width*c
        if not self.rows:
            decoder = zlib.decompressobj()
            total = (stride+1)*height
            self.raw = decoder.decompress(self.blocks, total+1)
            require(decoder.eof and len(self.raw) == total, 'Invalid PNG scanlines')
        while len(self.rows) < y+h:
            offset = len(self.rows)*(stride+1)
            mode = self.raw[offset]
            row = bytearray(self.raw[offset+1:offset+1+stride])
            prior = self.rows[-1] if self.rows else bytes(stride)
            require(mode <= 4, 'Unknown PNG filter')
            if mode == 2:
                row = bytes(map(lambda a, b: (a+b) & 255, row, prior))
            elif mode:
                for i in range(stride):
                    left = row[i-c] if i >= c else 0
                    if mode == 1:
                        predictor = left
                    elif mode == 3:
                        predictor = (left + prior[i]) // 2
                    else:
                        above, corner = prior[i], prior[i-c] if i >= c else 0
                        a, b = above-corner, left-corner
                        pa, pb, pc = abs(a), abs(b), abs(a+b)
                        predictor = left if pa <= pb and pa <= pc else above if pb <= pc else corner
                    row[i] = (row[i]+predictor) & 255
            self.rows.append(row)
        digest = hashlib.sha256()
        for row in self.rows[y:y+h]:
            digest.update(row[x*c:(x+w)*c])
        return digest.hexdigest()

    def similar(self, other):
        """Compare scanline bands for settling only. Replay requires exact regions."""
        if self.size != other.size or self.pixel_bytes != other.pixel_bytes:
            return False
        if self.blocks == other.blocks:
            return True
        # Compressed scanlines can differ even for identical images. Comparing
        # inflated bands is conservative and avoids decoding every Paeth pixel.
        stride = self.size[0]*self.pixel_bytes + 1
        total = stride*self.size[1]
        def bands(frame):
            data = zlib.decompressobj().decompress(frame.blocks, total+1)
            require(len(data) == total, 'Invalid PNG scanlines')
            step = stride*max(1, self.size[1]//64)
            return [zlib.crc32(data[i:i+step]) for i in range(0, total, step)]
        return sum(a != b for a,b in zip(bands(self), bands(other))) <= 2
