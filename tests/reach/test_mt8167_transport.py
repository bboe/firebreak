from __future__ import annotations

import struct
import types
from typing import TYPE_CHECKING

import pytest

from firebreak.reach import mt8167_transport as transport
from firebreak.ui import FatalError

if TYPE_CHECKING:
    from collections.abc import Iterator


class FakeDevice:
    def __init__(self, *, interface: object = None, reads: list = ()) -> None:
        self.interface = interface
        self.reads = list(reads)
        self.writes: list[bytes] = []

    def get_active_configuration(self) -> dict:
        return {(0, 0): self.interface}

    def read(self, _endpoint: int, _size: int, _timeout: int) -> bytes:
        item = self.reads.pop(0)
        if isinstance(item, type) and issubclass(item, BaseException):
            raise item()
        return item

    def write(self, _endpoint: int, data: bytes, _timeout: int) -> int:
        self.writes.append(bytes(data))
        return len(data)


class FakeEndpoint:
    def __init__(self, *, address: int, bulk: bool = True, packet: int = 512) -> None:
        self.bEndpointAddress = address
        self.bmAttributes = "bulk" if bulk else "interrupt"
        self.wMaxPacketSize = packet


class FakeInterface:
    def __init__(self, *, endpoints: list, identity: tuple = (255, 66, 3)) -> None:
        self.bInterfaceClass, self.bInterfaceSubClass, self.bInterfaceProtocol = (
            identity
        )
        self.endpoints = endpoints

    def __iter__(self) -> Iterator[object]:
        return iter(self.endpoints)


class FakeUSBError(Exception):
    pass


class FakeTimeoutError(FakeUSBError):
    pass


def good_interface() -> FakeInterface:
    return FakeInterface(
        endpoints=[
            FakeEndpoint(address=transport.EP_OUT),
            FakeEndpoint(address=transport.EP_IN),
        ]
    )


def make_core(
    *, claimed: list | None = None, device: object = None
) -> types.SimpleNamespace:
    kept = [] if claimed is None else claimed
    return types.SimpleNamespace(
        core=types.SimpleNamespace(
            USBError=FakeUSBError,
            USBTimeoutError=FakeTimeoutError,
            find=lambda **_: device,
        ),
        util=types.SimpleNamespace(
            ENDPOINT_TYPE_BULK="bulk",
            claim_interface=lambda _d, index: kept.append(index),
            dispose_resources=lambda _d: None,
            endpoint_type=lambda attributes: attributes,
            release_interface=lambda _d, _index: None,
        ),
    )


def session_over(reads: list) -> transport.Fastboot:
    return transport.Fastboot(core=make_core(), device=FakeDevice(reads=reads))


def test_attach_claims_the_interface(monkeypatch: pytest.MonkeyPatch) -> None:
    claimed: list[int] = []
    device = FakeDevice(interface=good_interface())
    monkeypatch.setattr(name="backend", target=transport, value=lambda: None)
    monkeypatch.setattr(
        name="pyusb",
        target=transport,
        value=lambda: make_core(claimed=claimed, device=device),
    )
    session = transport.attach()
    assert claimed == [transport.INTERFACE]
    assert session.device is device


def test_attach_reports_a_missing_device(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(name="backend", target=transport, value=lambda: None)
    monkeypatch.setattr(
        name="pyusb", target=transport, value=lambda: make_core(device=None)
    )
    with pytest.raises(FatalError, match="no fastboot device"):
        transport.attach()


def test_close_is_quiet() -> None:
    session_over([]).close()


def test_download_rejects_a_bad_ready() -> None:
    with pytest.raises(FatalError, match="refused the download"):
        session_over([b"FAILbusy"]).download(payload=b"\x00" * 16)


def test_download_streams_and_finishes() -> None:
    fastboot = session_over([b"DATA00000020", b"OKAY"])
    fastboot.download(payload=b"\x00" * 32)
    assert fastboot.device.writes[0] == b"download:00000020"


def test_ensure_accepts_a_locked_crumpet() -> None:
    session_over([b"OKAYCRUMPET", b"OKAYfalse", b"OKAY0x08000000"]).ensure(
        board="crumpet", bundle_size=0x1000
    )


def test_ensure_rejects_a_small_limit() -> None:
    with pytest.raises(FatalError, match="exceeds the download limit"):
        session_over([b"OKAYCRUMPET", b"OKAYfalse", b"OKAY0x00000010"]).ensure(
            board="crumpet", bundle_size=0x1000
        )


def test_ensure_rejects_an_unlocked_device() -> None:
    with pytest.raises(FatalError, match="does not report as locked"):
        session_over([b"OKAYCRUMPET", b"OKAYtrue"]).ensure(
            board="crumpet", bundle_size=0x10
        )


def test_exploit_transfers_builds_the_right_number_of_packets() -> None:
    chunks = list(transport.exploit_transfers(entry_thumb=0x45971001))
    assert len(chunks) == transport.SPLIT + 1
    total = sum(len(c) for c in chunks)
    assert total == (transport.SPLIT + 4) * transport.PACKET


def test_exploit_transfers_embeds_entry_thumb() -> None:
    blob = b"".join(transport.exploit_transfers(entry_thumb=0x45971001))
    offset = transport.FAKE_REQUEST - transport.COMMAND_BUFFER + 8
    (embedded,) = struct.unpack_from("<I", blob, offset)
    assert embedded == 0x45971001


def test_getvar_rejects_a_failure() -> None:
    with pytest.raises(FatalError, match="rejected getvar"):
        session_over([b"FAILnope"]).getvar(name="product")


def test_getvar_returns_the_value() -> None:
    assert session_over([b"OKAYCRUMPET"]).getvar(name="product") == "OKAYCRUMPET"


def test_hand_off_runs_the_sequence() -> None:
    reads = [
        b"OKAYCRUMPET",
        b"OKAYfalse",
        b"OKAY0x08000000",
        b"DATA00000020",
        b"OKAY",
        b"telemetry",
        *([FakeTimeoutError] * transport.IDLE_LIMIT),
    ]
    fastboot = session_over(reads)
    result = fastboot.hand_off(
        board="crumpet", entry_thumb=0x45971001, payload=b"\x00" * 32
    )
    assert result == ["telemetry"]
    assert len(fastboot.device.writes) >= transport.SPLIT + 1


def test_response_times_out() -> None:
    with pytest.raises(FatalError, match="did not answer"):
        session_over([]).response(timeout_ms=0)


def test_telemetry_stops_on_a_usb_error() -> None:
    assert session_over([FakeUSBError]).telemetry() == []


def test_validate_rejects_a_bad_endpoint() -> None:
    interface = FakeInterface(
        endpoints=[
            FakeEndpoint(address=transport.EP_OUT, packet=64),
            FakeEndpoint(address=transport.EP_IN),
        ]
    )
    with pytest.raises(FatalError, match="bulk endpoint"):
        transport.validate(core=make_core(), device=FakeDevice(interface=interface))


def test_validate_rejects_a_wrong_identity() -> None:
    interface = FakeInterface(endpoints=[], identity=(1, 2, 3))
    with pytest.raises(FatalError, match="unexpected fastboot interface"):
        transport.validate(core=make_core(), device=FakeDevice(interface=interface))


def test_write_exact_rejects_a_short_write() -> None:
    class ShortDevice(FakeDevice):
        def write(self, _endpoint: int, data: bytes, _timeout: int) -> int:
            self.writes.append(bytes(data))
            return len(data) - 1

    fastboot = transport.Fastboot(core=make_core(), device=ShortDevice())
    with pytest.raises(FatalError, match="short write"):
        fastboot.write_exact(data=b"abc")
