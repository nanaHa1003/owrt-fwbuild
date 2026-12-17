from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

ID_PATTERN = r"^[a-z0-9][a-z0-9_-]*$"
Identifier = Annotated[str, Field(pattern=ID_PATTERN)]
Package = Annotated[str, Field(pattern=r"^-?[A-Za-z0-9][A-Za-z0-9+._-]*$")]
Channel = Literal["stable", "snapshot"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Stable(Model):
    version: str = Field(pattern=r"^[0-9]{2}\.(0[1-9]|1[0-2])\.(0|[1-9][0-9]*)$")
    base_url: Literal["https://downloads.openwrt.org/releases"]


class Snapshot(Model):
    base_url: Literal["https://downloads.openwrt.org/snapshots"]


class Upstream(Model):
    stable: Stable
    snapshot: Snapshot


class Layer(Model):
    packages: list[Package] = Field(default_factory=list)


class Firmware(Model):
    channel: Channel
    filesystem: Literal["ext4", "squashfs"]


class Artifact(Model):
    type: Literal["sysupgrade", "sdcard"]
    pattern: str = Field(pattern=r"^\*-[a-z0-9._-]+$")
    required: bool = True


class Device(Layer):
    name: str = Field(min_length=1)
    target: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]*/[a-z0-9][a-z0-9_-]*$")
    profile: str = Field(pattern=r"^[a-z0-9][a-z0-9_.-]*$")
    build_enabled: bool = True
    provisional: bool = True
    firmware: Firmware
    features: list[Identifier] = Field(default_factory=list)
    artifacts: list[Artifact] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_patterns(self) -> Self:
        for artifact in self.artifacts:
            if artifact.type == "sysupgrade":
                prefix = f"*-{self.firmware.filesystem}-sysupgrade."
                if artifact.pattern not in {prefix + ext for ext in ("bin", "itb", "img.gz")}:
                    raise ValueError("Sysupgrade pattern must match the configured filesystem")
        return self
