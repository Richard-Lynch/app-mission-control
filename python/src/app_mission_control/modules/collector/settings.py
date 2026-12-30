"""The collector's settings, read from ``APP_MISSION_CONTROL_COLLECTOR_*``.

On the host none need be set. Those from ``app_via`` on are the collector services' (the local
run's Compose file sets them, designs D20 and D21); the host's ``make collect`` leaves them unset.
"""

from pathlib import Path
from typing import Self

from pydantic import Field, HttpUrl, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class CollectorSettings(BaseSettings):
    """Where the collector finds its config file, and the app when the file does not say."""

    model_config = SettingsConfigDict(
        env_prefix="APP_MISSION_CONTROL_COLLECTOR_",
        frozen=True,
        extra="ignore",
    )

    config: Path = Field(
        default=Path("~/.config/app-mission-control/collector.toml"),
        description=(
            "The config file: on the host, outside git (design D10). `--config` overrides it; "
            "docs/collector.example.toml is an invented one to copy."
        ),
    )
    app_url: HttpUrl | None = Field(
        default=None,
        description=(
            "Where the app is, for a config file that does not say (`app_url`). `make collect` "
            "sets it to the local run's address from the one port project.mk defines "
            "(LOCAL_PORT), so the collector and `make local-up` agree. Nothing is assumed "
            "without it: a file with no `app_url` is then an error."
        ),
    )
    app_via: HttpUrl | None = Field(
        default=None,
        description=(
            "Where to connect to reach the app, when that is not the address the app answers "
            "to. The collector service connects to the app's name on the Compose network "
            "(`http://app:8000`) and still asks for `app_url`'s host, the one origin the "
            "request guard answers to (D7), so the guard's allowlist gains nothing. Unset on "
            "the host: the collector connects to `app_url` itself."
        ),
    )
    github_tokens_dir: Path | None = Field(
        default=None,
        description=(
            "A directory holding one read-only GitHub token per owner, each in a file named "
            "after the owner in lower case. Set, the GitHub source calls GitHub's API itself "
            "with the token of the owner it is asking about, read again at the start of each "
            "cycle and after any HTTP 401. Unset (the host), it runs the host's `gh` on its "
            "own sign-in, and no token is read."
        ),
    )
    github_api_url: HttpUrl = Field(
        default=HttpUrl("https://api.github.com"),
        description=(
            "GitHub's API, for the collector service. Only the end-to-end test names "
            "another: its invented GitHub. Read only when `github_tokens_dir` is set. An "
            "address that is not `https` is refused at startup, since a token sent to it "
            "would go in clear, unless `github_api_plain_http_for_tests` is on."
        ),
    )
    github_api_plain_http_for_tests: bool = Field(
        default=False,
        description=(
            "For tests alone: lets `github_api_url` be a plain `http` address. The "
            "end-to-end test turns it on for its invented GitHub, which is on the "
            "collector's own network and is sent invented tokens. Never set it otherwise."
        ),
    )
    github_proxy: HttpUrl | None = Field(
        default=None,
        description=(
            "An HTTP proxy the collector service reaches GitHub's API through: the local "
            "run's `egress` service, the only way out of the collector's network, which "
            "opens a tunnel to GitHub's API and to nothing else. Read only when "
            "`github_tokens_dir` is set; requests to the app never go through it."
        ),
    )

    system_ssh_dir: Path | None = Field(
        default=None,
        description=(
            "A directory holding the SSH key (`id_ed25519`) and the `known_hosts` the system "
            "source measures the Mac with (D21). Only the local run's `system` service has "
            "one; without it the source cannot run."
        ),
    )
    system_proxy: str | None = Field(
        default=None,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9.-]*:[0-9]{1,5}$",
        description=(
            "The HTTP proxy (host:port) ssh reaches the Mac through: the local run's "
            "`system-egress` service, which opens a tunnel to the Mac's SSH port and to "
            "nothing else."
        ),
    )

    @model_validator(mode="after")
    def _tokens_go_over_tls(self) -> Self:
        if self.github_api_url.scheme != "https" and not self.github_api_plain_http_for_tests:
            msg = (
                "APP_MISSION_CONTROL_COLLECTOR_GITHUB_API_URL must be an https address: a "
                "token sent to any other would go in clear"
            )
            raise ValueError(msg)
        return self
