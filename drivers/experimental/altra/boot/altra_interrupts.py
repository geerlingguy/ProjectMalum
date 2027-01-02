# SPDX-License-Identifier: MIT
"""Finds an interrupt of a PCI segment that no device uses: ACPI lists the segment's interrupts in the DSDT, in _PRT of its host bridge.
ACPI 6.5: 6.2.13 (_PRT), 20.2 (AML); PCI-to-PCI Bridge Architecture Specification 1.2, 9.1 (how bridges turn the pins).
"""
from __future__ import annotations

import re
from collections.abc import Iterable

AML_BYTES = {0x0A: 1, 0x0B: 2, 0x0C: 4, 0x0E: 8}


class RouteError(ValueError):
    pass


def _integer(aml: bytes, at: int) -> tuple[int, int]:
    """A constant, and where the next thing starts"""
    if aml[at] in (0, 1):
        return aml[at], at + 1
    size = AML_BYTES.get(aml[at])
    if size is None:
        raise RouteError("the DSDT has something else than a plain number in _PRT or _SEG")
    return int.from_bytes(aml[at + 1:at + 1 + size], "little"), at + 1 + size


def _package(aml: bytes, at: int) -> tuple[int, int]:
    """Where the contents behind a PkgLength start and end"""
    more = aml[at] >> 6
    length = aml[at] & (0xF if more else 0x3F)
    for i in range(more):
        length |= aml[at + 1 + i] << (4 + 8 * i)
    return at + 1 + more, at + length


def routes(dsdt: bytes, segment: int) -> dict[tuple[int, int], int]:
    """The GIC's interrupt for each device number on the root bus and pin, INTA being 0"""
    bodies = []
    for device in re.finditer(rb"\x5b\x82", dsdt):
        start, end = _package(dsdt, device.end())
        body = dsdt[start:end]
        seg, prt = body.find(b"\x08_SEG"), body.find(b"\x08_PRT\x12")
        if seg >= 0 and prt >= 0 and _integer(body, seg + 5)[0] == segment:
            bodies.append((len(body), prt + 6, body))
    if not bodies:
        raise RouteError(f"the DSDT lists no interrupts for PCI segment {segment}")
    _, at, body = min(bodies)  # without the devices around it
    at, end = _package(body, at)
    at, found = at + 1, {}
    while at < end:
        if body[at] != 0x12:
            raise RouteError("the DSDT has something else than packages in _PRT")
        entry, after = _package(body, at + 1)
        values, entry = [], entry + 1
        for _ in range(4):
            value, entry = _integer(body, entry)
            values.append(value)
        address, pin, source, number = values
        if source:
            raise RouteError("the DSDT's interrupts go through a link device")
        found[address >> 16, pin] = number
        at = after
    return found


def root_pin(pin: int, devices: list[int]) -> tuple[int, int]:
    """Where a function's pin arrives on the root bus. devices: the device numbers from the root bus to the function."""
    return devices[0], (pin + sum(devices[1:])) % 4


def spare(of: dict[tuple[int, int], int], pins: Iterable[tuple[int, int]], taken: set[int]) -> int:
    """One that neither a function's pin leads to nor Linux uses"""
    free = set(of.values()) - {of[pin] for pin in pins if pin in of} - taken
    if not free:
        raise RouteError("every interrupt of the PCI segment is in use")
    return min(free)


def firmware_bar(log: str, bdf: str, number: int = 0) -> int:
    """A BAR as UEFI left it, from Linux's log. Linux may move it, and macOS starts without Linux."""
    found = re.search(re.escape(bdf) + rf": (?:BAR {number}|reg {0x10 + 4 * number:#x}:) \[mem 0x([0-9a-f]+)-0x[0-9a-f]+(?: 64bit)?(?: pref)?\](?!: assigned)", log)
    if not found:
        raise RouteError(f"the kernel's log doesn't say where UEFI put {bdf}: restart Linux and run this again")
    return int(found[1], 16)


def firmware_ranges(log: str, bdf: str) -> dict[int, tuple[int, int]]:
    """The address and size of each memory BAR, and of the option ROM as number 8, as UEFI left them: Linux may move and resize them."""
    found = {}
    for name, first, last in re.findall(re.escape(bdf) + r": (BAR \d|ROM|reg 0x[0-9a-f]+:) \[mem 0x([0-9a-f]+)-0x([0-9a-f]+)(?: 64bit)?(?: pref)?\](?!: )", log):
        number = 8 if name == "ROM" else int(name[4:]) if name[0] == "B" else (int(name[4:-1], 16) - 0x10) // 4
        found.setdefault(number, (int(first, 16), int(last, 16) + 1 - int(first, 16)))
    return found


def interrupt_pin(config: bytes) -> int | None:
    """INTA is 0"""
    return config[0x3D] - 1 if config[0x3D] else None
