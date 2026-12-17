"""Platform-independent disk metadata model."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Disk:
    id: str
    name: str
    size: int
    protocol: str
    readonly: bool
    block_size: int
    device: str = ""
    raw: str = ""

    def __post_init__(self):
        if not self.device:
            object.__setattr__(self, "device", f"/dev/{self.id}")
        if not self.raw:
            object.__setattr__(self, "raw", f"/dev/r{self.id}")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "size": self.size,
            "protocol": self.protocol,
            "readonly": self.readonly,
            "block_size": self.block_size,
            "device": self.device,
            "raw": self.raw,
        }
