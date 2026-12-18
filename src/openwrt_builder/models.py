from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, RootModel, model_validator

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


Checksum = Annotated[str, Field(pattern="^[0-9a-f]{64}$")]


class Pin(Model):
    tag: str = Field(pattern=r"^v[0-9]+\.[0-9]+\.[0-9]+$")
    asset: str
    sha256: Checksum


class Theme(Pin):
    kind: Literal["apk"]
    repository: Literal["jerrykuku/luci-theme-argon"]
    architecture: Literal["noarch"]
    version: str
    destination: Literal["packages"]

    @model_validator(mode="after")
    def check_asset(self) -> Self:
        import re

        if (
            not re.fullmatch(re.escape(self.tag[1:]) + r"-r[0-9]+", self.version)
            or self.asset != f"luci-theme-argon-{self.version}.apk"
        ):
            raise ValueError("Argon tag and APK disagree. Refresh the external pin.")
        return self


class Tool(Pin):
    kind: Literal["executable"]
    repository: Literal["upx/upx"]
    architecture: Literal["aarch64"]
    member: str
    destination: Literal["/usr/bin/upx"]
    mode: Literal["0755"]
    executable_sha256: Checksum

    @model_validator(mode="after")
    def check_asset(self) -> Self:
        base = f"upx-{self.tag[1:]}-arm64_linux"
        if self.asset != base + ".tar.xz" or self.member != base + "/upx":
            raise ValueError("UPX tag and archive disagree. Refresh the external pin.")
        return self


class External(RootModel[Annotated[Theme | Tool, Field(discriminator="kind")]]):
    pass


InstalledName = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9+._-]*$")]


class Services(Model):
    disabled: list[InstalledName] = Field(default_factory=list)
    enabled: list[InstalledName] = Field(default_factory=list)


class Validation(Model):
    required_packages: list[InstalledName] = Field(default_factory=list)
    required_commands: list[InstalledName] = Field(default_factory=list)
    checks: list[
        Literal["mbedtls-stream", "full-wpad", "travelmate-disabled", "sqm-disabled"]
    ] = Field(default_factory=list)


class Layer(Model):
    external_packages: list[Identifier] = Field(default_factory=list)
    packages: list[Package] = Field(default_factory=list)
    services: Services = Field(default_factory=Services)
    validation: Validation = Field(default_factory=Validation)


class Firmware(Model):
    channel: Channel
    filesystem: Literal["ext4", "squashfs"]


class Artifact(Model):
    type: Literal["sysupgrade", "sdcard", "factory"]
    purposes: list[Literal["upgrade", "install", "recovery"]] = Field(min_length=1)
    pattern: str = Field(pattern=r"^\*-[a-z0-9._-]+$")
    required: bool = True


class DeviceProfile(Model):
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
        kinds = [a.type for a in self.artifacts]
        if len(set(kinds)) != len(kinds) or not any(
            a.type == "sysupgrade" and a.required for a in self.artifacts
        ):
            raise ValueError("Require one sysupgrade and unique artifact types")
        for artifact in self.artifacts:
            uses = set(artifact.purposes)
            if len(uses) != len(artifact.purposes):
                raise ValueError("Duplicate artifact purpose")
            if artifact.type == "sdcard":
                if "upgrade" in uses or artifact.pattern != "*-sdcard.img.gz":
                    raise ValueError("Invalid SD card purpose or filename")
            if artifact.type == "factory":
                if (
                    uses != {"install"}
                    or artifact.pattern != f"*-{self.firmware.filesystem}-factory.bin"
                ):
                    raise ValueError("Invalid factory purpose or filename")
            if artifact.type == "sysupgrade":
                if "upgrade" not in uses or (
                    len(uses) > 1 and not artifact.pattern.endswith(".img.gz")
                ):
                    raise ValueError("Invalid sysupgrade purpose")
                prefix = f"*-{self.firmware.filesystem}-sysupgrade."
                if artifact.pattern not in {prefix + ext for ext in ("bin", "itb", "img.gz")}:
                    raise ValueError("Sysupgrade pattern must match the configured filesystem")
        return self


class Device(Layer, DeviceProfile):
    pass


class OverlayFile(Model):
    sha256: Checksum
    mode: int


class ResolvedDevice(DeviceProfile):
    """The effective configuration after layer and catalog resolution."""

    packages: list[Package]
    external_packages: dict[Identifier, Theme | Tool]
    overlays: dict[str, OverlayFile]
    services: Services
    validation: Validation
