"""Niimbot B1 nyomtató – csomagalapú bitkép protokoll (USB soros port vagy BLE).

Csomag: 55 55 | cmd | len | data... | xor(cmd, len, data) | AA AA
A matrica képét a böngésző rajzolja (<canvas>), a szerver csak 1 bites
bitképpé alakítja és elküldi. Így a Bluetooth-os és az USB-s nyomtatás
pontosan ugyanazt a matricát adja.
"""
from __future__ import annotations

import asyncio
import base64
import io
import struct
import time

from PIL import Image

SERVICE_UUID = "e7810a71-73ae-499d-8c15-faa9aef0c3f2"
CHAR_UUID = "bef8d6c9-9c21-4c9e-b632-bd58c1009f9f"
PRINTHEAD_PX = 384  # B1: 48 mm × 8 pont/mm


class Cmd:
    START_PRINT = 0x01
    START_PAGE_PRINT = 0x03
    SET_DIMENSION = 0x13
    SET_LABEL_DENSITY = 0x21
    SET_LABEL_TYPE = 0x23
    GET_PRINT_STATUS = 0xA3
    IMAGE_ROW = 0x85
    END_PAGE_PRINT = 0xE3
    END_PRINT = 0xF3
    ERROR = 0xDB


class PrinterError(Exception):
    pass


def build_packet(cmd: int, data: bytes = b"") -> bytes:
    chk = cmd ^ len(data)
    for b in data:
        chk ^= b
    return bytes([0x55, 0x55, cmd, len(data)]) + data + bytes([chk & 0xFF, 0xAA, 0xAA])


class PacketReader:
    def __init__(self) -> None:
        self.buf = bytearray()

    def feed(self, chunk: bytes) -> list[tuple[int, bytes]]:
        self.buf += chunk
        out: list[tuple[int, bytes]] = []
        while True:
            i = self.buf.find(b"\x55\x55")
            if i < 0:
                if self.buf[-1:] == b"\x55":
                    del self.buf[:-1]
                else:
                    self.buf.clear()
                break
            if i:
                del self.buf[:i]
            if len(self.buf) < 4:
                break
            ln = self.buf[3]
            total = 4 + ln + 3
            if len(self.buf) < total:
                break
            pkt = bytes(self.buf[:total])
            if pkt[-2:] != b"\xaa\xaa":
                del self.buf[:2]
                continue
            cmd, data = pkt[2], pkt[4:4 + ln]
            chk = cmd ^ ln
            for b in data:
                chk ^= b
            del self.buf[:total]
            if chk == pkt[4 + ln]:
                out.append((cmd, data))
        return out


# ---------------------------------------------------------------------------
# Kép
# ---------------------------------------------------------------------------

def decode_data_url(data_url: str) -> Image.Image:
    b64 = data_url.split(",", 1)[1] if "," in data_url else data_url
    return Image.open(io.BytesIO(base64.b64decode(b64)))


def to_print_bitmap(img: Image.Image) -> tuple[int, int, list[bytes]]:
    """1 bites sorok (1 = fekete pont), szélesség 8-cal osztható, max 384 px."""
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        bg = Image.new("RGBA", img.size, (255, 255, 255, 255))
        img = Image.alpha_composite(bg, img)
    gray = img.convert("L")
    if gray.width > PRINTHEAD_PX:
        gray = gray.resize((PRINTHEAD_PX, round(gray.height * PRINTHEAD_PX / gray.width)))
    w = gray.width + (-gray.width % 8)
    if w != gray.width:
        padded = Image.new("L", (w, gray.height), 255)
        padded.paste(gray, (0, 0))
        gray = padded
    bw = gray.point(lambda p: 255 if p >= 128 else 0, mode="1")
    raw = bw.tobytes()  # 1 = fehér
    bpr = w // 8
    rows = [bytes((~b) & 0xFF for b in raw[y * bpr:(y + 1) * bpr]) for y in range(gray.height)]
    return w, gray.height, rows


def _pixel_counts(row: bytes) -> bytes:
    n = len(row)
    parts = [row[: n // 3], row[n // 3: 2 * n // 3], row[2 * n // 3:]]
    return bytes(min(255, sum(bin(b).count("1") for b in p)) for p in parts)


def image_packets(rows: list[bytes]) -> list[bytes]:
    return [build_packet(Cmd.IMAGE_ROW, struct.pack(">H", y) + _pixel_counts(r) + b"\x01" + r)
            for y, r in enumerate(rows)]


# ---------------------------------------------------------------------------
# Kapcsolatok
# ---------------------------------------------------------------------------

class SerialTransport:
    packet_delay = 0.0

    def __init__(self, port: str, baud: int = 115200) -> None:
        self.port, self.baud, self.ser = port, baud, None

    async def open(self) -> None:
        import serial  # pyserial
        if not self.port:
            raise PrinterError("Nincs beállítva soros port (Admin → Beállítások).")
        self.ser = await asyncio.to_thread(serial.Serial, self.port, self.baud, timeout=0.05)

    async def write(self, data: bytes) -> None:
        await asyncio.to_thread(self.ser.write, data)

    async def read(self, timeout: float) -> bytes:
        def _r():
            end = time.monotonic() + timeout
            while time.monotonic() < end:
                chunk = self.ser.read(256)
                if chunk:
                    return chunk
            return b""
        return await asyncio.to_thread(_r)

    async def close(self) -> None:
        if self.ser:
            await asyncio.to_thread(self.ser.close)


class BleTransport:
    packet_delay = 0.01

    def __init__(self, name_prefix: str = "B1") -> None:
        self.name_prefix = name_prefix or "B1"
        self.client = None
        self.queue: asyncio.Queue[bytes] = asyncio.Queue()

    async def open(self) -> None:
        from bleak import BleakClient, BleakScanner
        dev = await BleakScanner.find_device_by_filter(
            lambda d, ad: (d.name or "").startswith(self.name_prefix), timeout=10)
        if not dev:
            raise PrinterError(f"Nem található „{self.name_prefix}” nevű Bluetooth nyomtató. Be van kapcsolva?")
        self.client = BleakClient(dev)
        await self.client.connect()
        await self.client.start_notify(CHAR_UUID, lambda _c, data: self.queue.put_nowait(bytes(data)))

    async def write(self, data: bytes) -> None:
        await self.client.write_gatt_char(CHAR_UUID, data, response=False)

    async def read(self, timeout: float) -> bytes:
        try:
            return await asyncio.wait_for(self.queue.get(), timeout)
        except asyncio.TimeoutError:
            return b""

    async def close(self) -> None:
        if self.client:
            await self.client.disconnect()


class NiimbotB1:
    def __init__(self, transport) -> None:
        self.t = transport
        self.reader = PacketReader()

    async def transceive(self, cmd: int, data: bytes, resp_offset: int = 1, timeout: float = 3.0) -> bytes:
        await self.t.write(build_packet(cmd, data))
        want = (cmd + resp_offset) & 0xFF
        end = time.monotonic() + timeout
        while (left := end - time.monotonic()) > 0:
            for c, d in self.reader.feed(await self.t.read(left)):
                if c == want:
                    return d
                if c == Cmd.ERROR:
                    raise PrinterError(f"Nyomtatóhiba (kód: {d[0] if d else '?'}) – van címke, zárva a fedél?")
        raise PrinterError(f"A nyomtató nem válaszolt (0x{cmd:02X}).")

    async def print_rows(self, width: int, height: int, rows: list[bytes], quantity: int = 1,
                         density: int = 3, label_type: int = 1, status_timeout: float | None = None,
                         end_tries: int = 20) -> None:
        quantity = max(1, min(int(quantity), 99))
        await self.transceive(Cmd.SET_LABEL_DENSITY, bytes([max(1, min(5, density))]), 16)
        await self.transceive(Cmd.SET_LABEL_TYPE, bytes([label_type]), 16)
        await self.transceive(Cmd.START_PRINT, struct.pack(">H", quantity) + b"\x00\x00\x00\x00\x00")
        await self.transceive(Cmd.START_PAGE_PRINT, b"\x01")
        await self.transceive(Cmd.SET_DIMENSION, struct.pack(">HHH", height, width, quantity))
        for pkt in image_packets(rows):
            await self.t.write(pkt)
            if self.t.packet_delay:
                await asyncio.sleep(self.t.packet_delay)
        await self.transceive(Cmd.END_PAGE_PRINT, b"\x01")

        # a nyomtatás csak akkor sikeres, ha a nyomtató igazolja a kész oldalakat
        end = time.monotonic() + (status_timeout if status_timeout is not None else 15 + 4 * quantity)
        page = 0
        while time.monotonic() < end:
            try:
                st = await self.transceive(Cmd.GET_PRINT_STATUS, b"\x01", 16, timeout=min(1.5, max(0.05, end - time.monotonic())))
                if len(st) >= 2:
                    page = struct.unpack(">H", st[:2])[0]
                    if page >= quantity:
                        break
            except PrinterError:
                pass
            await asyncio.sleep(0.3 if status_timeout is None else 0.02)
        # hiba esetén is lezárjuk a nyomtatót (END_PRINT), és csak utána dobjuk az eredeti hibát
        failure = None
        if page < quantity:
            failure = PrinterError(f"A nyomtató nem igazolta a nyomtatást ({page}/{quantity} kész). "
                                   "Van címke, zárva a fedél?")
        ended = False
        for _ in range(min(end_tries, 3) if failure else end_tries):
            try:
                r = await self.transceive(Cmd.END_PRINT, b"\x01", timeout=1.0 if status_timeout is None else 0.05)
                if r and r[0]:
                    ended = True
                    break
            except PrinterError:
                pass
            await asyncio.sleep(0.2 if status_timeout is None else 0.01)
        if failure:
            raise failure
        if not ended:
            raise PrinterError("A nyomtatás lezárása nem sikerült. Ellenőrizd a nyomtatót.")


_print_lock = asyncio.Lock()


async def print_data_url(data_url: str, quantity: int, settings: dict) -> None:
    mode = settings.get("print_mode")
    if mode == "usb":
        transport = SerialTransport(settings.get("serial_port", ""))
    elif mode in ("ble_server", "bluetooth"):     # „bluetooth” = a böngészős mód; telefonról a szerver gép Bluetooth-ja nyomtat
        transport = BleTransport(settings.get("ble_name", "B1"))
    else:
        raise PrinterError("A szerveroldali nyomtatás nincs bekapcsolva (Admin → Beállítások → Nyomtatási mód).")
    width, height, rows = to_print_bitmap(decode_data_url(data_url))
    async with _print_lock:
        try:
            await transport.open()
            await NiimbotB1(transport).print_rows(width, height, rows, quantity,
                                                  int(settings.get("print_density", 3)))
        finally:
            try:
                await transport.close()
            except Exception:  # noqa: BLE001
                pass


def list_serial_ports() -> list[dict]:
    try:
        from serial.tools import list_ports
    except ImportError:
        return []
    return [{"device": p.device, "description": p.description} for p in list_ports.comports()]


async def check_status(settings: dict) -> dict:
    """{"state": "ok" | "off" | "na", "text": ...}. na = nincs szerveroldali nyomtató (A4 / kikapcsolva / böngészős Bluetooth)."""
    mode = settings.get("print_mode")
    if mode == "usb":
        port = settings.get("serial_port", "")
        if not port:
            return {"state": "off", "text": "Nincs soros port beállítva"}
        ports = {p["device"] for p in await asyncio.to_thread(list_serial_ports)}
        return {"state": "ok", "text": "USB-nyomtató"} if port in ports else {"state": "off", "text": f"{port} nem csatlakozik"}
    if mode == "ble_server":
        if _print_lock.locked():
            return {"state": "ok", "text": "Nyomtat…"}
        try:
            from bleak import BleakScanner
            prefix = settings.get("ble_name", "B1") or "B1"
            dev = await BleakScanner.find_device_by_filter(lambda d, ad: (d.name or "").startswith(prefix), timeout=3)
        except Exception:  # noqa: BLE001 – nincs Bluetooth-adapter / bleak
            return {"state": "off", "text": "Bluetooth nem elérhető"}
        return {"state": "ok", "text": "B1 elérhető"} if dev else {"state": "off", "text": "B1 nem található"}
    return {"state": "na", "text": ""}
