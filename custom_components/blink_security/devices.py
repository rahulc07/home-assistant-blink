"""Stable Blink device identifiers and discovery from the homescreen."""

from collections.abc import Iterator
from dataclasses import dataclass

from blinkpy.helpers.constants import ONLINE


def connectivity(row: dict) -> bool | None:
    status = row.get("status")
    return ONLINE.get(status.lower()) if isinstance(status, str) else None


CAMERA_TYPES = {"doorbells": "doorbell", "owls": "mini", "cameras": "default"}
MODELS = {
    "networks": "Security system",
    "doorbells": "Video Doorbell",
    "owls": "Mini",
    "cameras": "Camera",
    "sync_modules": "Sync Module",
}


@dataclass(frozen=True)
class Device:
    group: str
    network: int
    id: int

    @property
    def camera_type(self) -> str:
        return CAMERA_TYPES[self.group]

    @property
    def key(self) -> str:
        return f"{self.network}_{self.group}_{self.id}"

    def lookup(self, data: dict) -> dict:
        for row in data.get(self.group) or []:
            if str(row.get("id")) == str(self.id) and str(
                row.get("network_id", self.network)
            ) == str(self.network):
                return row
        return {}


def devices(data: dict, *groups: str) -> Iterator[Device]:
    for group in groups or CAMERA_TYPES:
        for row in data.get(group) or []:
            if row.get("onboarded") is False:
                continue
            try:
                yield Device(
                    group,
                    int(row["id"] if group == "networks" else row["network_id"]),
                    int(row["id"]),
                )
            except (TypeError, KeyError, ValueError):
                continue
