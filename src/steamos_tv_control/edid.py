"""Read a TV's EDID: who made it, its CEC address, and which display modes it reports."""

from __future__ import annotations

from dataclasses import dataclass, field

from .cec import INVALID_PHYS
from .vic import VIC

HEADER = bytes.fromhex("00ffffffffffff00")


@dataclass(frozen=True, order=True)
class Mode:
    width: int
    height: int
    hz: int
    interlaced: bool = False

    def __str__(self) -> str:
        return f"{self.width}x{self.height}{'i' if self.interlaced else ''} at {self.hz} Hz"


@dataclass
class Edid:
    maker: str = ""
    product: int = 0
    name: str = ""
    physical: int = INVALID_PHYS
    modes: list[Mode] = field(default_factory=list)

    @property
    def key(self) -> str:
        """Identifies a TV model without its serial number."""
        safe = "".join(c if c.isalnum() else "-" for c in self.name).strip("-").lower()
        return f"{self.maker.lower()}-{self.product:04x}" + (f"-{safe}" if safe else "")

    @property
    def label(self) -> str:
        maker = {"SAM": "Samsung", "GSM": "LG", "SNY": "Sony", "PHL": "Philips",
                 "TCL": "TCL", "HEC": "Hisense", "MEI": "Panasonic"}.get(self.maker, self.maker)
        return f"{maker} {self.name}".strip() if self.name.lower() != maker.lower() else maker

    def best(self) -> Mode | None:
        return max(self.modes, key=lambda m: (m.width * m.height, m.hz), default=None)


def _dtd(block: bytes) -> Mode | None:
    clock = int.from_bytes(block[0:2], "little") * 10_000
    if not clock:
        return None
    h_active = block[2] | (block[4] & 0xF0) << 4
    h_total = h_active + (block[3] | (block[4] & 0x0F) << 8)
    v_active = block[5] | (block[7] & 0xF0) << 4
    v_total = v_active + (block[6] | (block[7] & 0x0F) << 8)
    if not (h_active and v_active):
        return None
    interlaced = bool(block[17] & 0x80)
    hz = round(clock / (h_total * v_total))
    return Mode(h_active, v_active * (2 if interlaced else 1), hz, interlaced)


def parse(data: bytes) -> Edid | None:
    if len(data) < 128 or data[:8] != HEADER or sum(data[:128]) % 256:
        return None
    raw = int.from_bytes(data[8:10], "big")
    edid = Edid(
        maker="".join(chr(((raw >> s) & 31) + 64) for s in (10, 5, 0)),
        product=int.from_bytes(data[10:12], "little"),
    )
    modes: set[Mode] = set()
    for off in range(54, 126, 18):
        block = data[off : off + 18]
        if block[0] or block[1]:
            mode = _dtd(block)
            if mode:
                modes.add(mode)
        elif block[3] == 0xFC:
            text = block[5:18].split(b"\n")[0]
            edid.name = "".join(chr(b) for b in text if 32 <= b < 127).strip()
    for index in range(1, min(data[126], len(data) // 128 - 1) + 1):
        ext = data[index * 128 : (index + 1) * 128]
        if ext[0] == 0x02 and sum(ext) % 256 == 0:
            _cta(ext, edid, modes)
    edid.modes = sorted(modes, key=lambda m: (-m.width * m.height, -m.hz, m.interlaced))
    return edid


def _cta(ext: bytes, edid: Edid, modes: set[Mode]) -> None:
    dtd_start = ext[2]
    pos = 4
    while dtd_start and pos < min(dtd_start, 127):
        tag, length = ext[pos] >> 5, ext[pos] & 31
        body = ext[pos + 1 : pos + 1 + length]
        if pos + 1 + length > min(dtd_start, 127):
            break
        if tag == 2:
            for svd in body:
                # Codes 129-192 are codes 1-64 with a "native" flag on top.
                _add_vic(svd & 127 if 129 <= svd <= 192 else svd, modes)
        elif tag == 3 and body[:3] == b"\x03\x0c\x00":
            if len(body) >= 5:
                edid.physical = int.from_bytes(body[3:5], "big")
            _hdmi_4k(body, modes)
        elif tag == 7 and body[:1] == b"\x0e":  # modes offered only with 4:2:0 color
            for svd in body[1:]:
                _add_vic(svd, modes)
        pos += 1 + length
    if dtd_start >= 4:
        for off in range(dtd_start, 127 - 18 + 1, 18):
            mode = _dtd(ext[off : off + 18])
            if mode is None:
                break
            modes.add(mode)


def _add_vic(code: int, modes: set[Mode]) -> None:
    if code in VIC:
        width, height, interlaced, hz = VIC[code]
        modes.add(Mode(width, height, hz, interlaced))


def _hdmi_4k(body: bytes, modes: set[Mode]) -> None:
    """HDMI 1.4 lists its four 4K modes separately from the usual codes."""
    if len(body) < 8 or not body[7] & 0x20:
        return
    pos = 8 + (2 if body[7] & 0x80 else 0) + (2 if body[7] & 0x40 else 0)
    if pos + 1 >= len(body):
        return
    count = body[pos + 1] >> 5
    table = {1: (3840, 30), 2: (3840, 25), 3: (3840, 24), 4: (4096, 24)}
    for code in body[pos + 2 : pos + 2 + count]:
        if code in table:
            width, hz = table[code]
            modes.add(Mode(width, 2160, hz))
